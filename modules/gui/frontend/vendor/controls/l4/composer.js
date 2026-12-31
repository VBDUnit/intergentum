// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Composer — поле ввода мультимодального сообщения (letter_feed_design §17).
//
// Аналогия: textbox против richtextbox. Визуально то же поле, возможности шире:
// посреди текста живут ЧАНКИ. Наружу отдаёт плоский набор чанков — в системе
// нет «текста с вставками», текст это ВИД чанка.
//
// Устройство:
//   DOM — истина для текста и порядка. Модель ВЫВОДИТСЯ обходом при чтении.
//   Полезная нагрузка чанков лежит в _map по id; в DOM у атома только id.
//   Оформление хранится как markdown в текстовом чанке, поэтому словарь
//   редактора ⊆ подмножество, которое понимает наш парсер.
//
// Почему не перерисовываем DOM на ввод: это убивает каретку и РОДНОЙ undo.
// По той же причине все правки идут через execCommand (он устарел, но
// единственный сохраняет историю браузера) — своя хирургия над Range
// означала бы, что undo мы пишем сами.
//
// Координаты выделения — единицы: символ = 1, ЧАНК = 1 (как объект-заменитель
// в RichEdit). Разметка в координаты не входит: звёздочки полужирного не
// адресуются. Поэтому смещения выделения ≠ смещения в markdown из getChunks —
// ровно как Text против Rtf у RichTextBox.
//
// API:
//   setChunks(list) / getChunks()
//   getSelection() → {start, length} / setSelection(start, len)
//   getSelectedChunks() / replaceSelection(chunks)   ← базовая операция;
//                                                     вставка это replaceSelection([ch])
//   queryFormat() → {bold, italic, mono, list} (true | false | 'mixed')
//   applyFormat(name, on) / undo() / redo()
//   setMenu(ids)  — какие пункты контекстного меню показывать
//   onChange, onSelectionChange, onFiles — колбеки в opts
//
// Ноль кнопок в самом контроле: оформление через контекстное меню, решение о
// составе меню принимает тот, кто контрол использует.

import {composerInput} from './composer_input.js';
import {Pool}        from '../l1/pool.js';
import {ContextMenu} from './contextmenu.js';
import {Spinner}     from './spinner.js';
import {Texts, liveSet} from '../l1/texts.js';

const live = liveSet();

// Подписи клавиш — по платформе: на Mac модификатор ⌘, повтор — ⇧⌘Z
// (Ctrl+Y там не работает). Сами сочетания обрабатывает браузер в
// contenteditable, меню лишь показывает их.
const MAC = typeof navigator !== 'undefined' &&
  /Mac|iPhone|iPad|iPod/i.test((navigator.userAgentData && navigator.userAgentData.platform) || navigator.platform || '');
const SC = MAC
  ? {bold: '⌘B', italic: '⌘I', undo: '⌘Z', redo: '⇧⌘Z'}
  : {bold: 'Ctrl+B', italic: 'Ctrl+I', undo: 'Ctrl+Z', redo: 'Ctrl+Y'};

const ATOM = 'ctrl-composer__atom';
let uid = 0;

const esc = (s) => String(s).replace(/[&<>]/g, (c) => ({'&': '&amp;', '<': '&lt;', '>': '&gt;'}[c]));

// Белый список для вставки из ворда: полужирность выживает, суп не проходит.
const PASTE_OK = new Set(['B', 'STRONG', 'I', 'EM', 'CODE', 'UL', 'OL', 'LI', 'BR']);

function sanitize(html) {
  const src = document.createElement('div');
  src.innerHTML = html;
  const out = document.createElement('div');
  (function walk(from, to) {
    for (const n of Array.from(from.childNodes)) {
      if (n.nodeType === 3) { to.appendChild(document.createTextNode(n.nodeValue)); continue; }
      if (n.nodeType !== 1) continue;
      if (PASTE_OK.has(n.tagName)) {
        const el = document.createElement(n.tagName);   // без атрибутов и стилей
        to.appendChild(el);
        walk(n, el);
      } else {
        walk(n, to);                                    // тег в мусор, содержимое наружу
      }
    }
  })(src, out);
  return out.innerHTML;
}

const isImage = (ch) => !!(ch && (ch.type === 'image' || (ch.src && ch.w && ch.h)));

// Кап на размер файла для эскиза. Не безопасность, а живучесть: в <img>
// скриптов нет, но парсинг и растризация наши — одна картинка с безумными
// путями или фильтрами (SVG умеет быть бомбой) способна подвесить кадр.
// Крупнее — плашка с именем, без blob-URL вовсе.
export const COMPOSER_THUMB_MAX_BYTES = 8 * 1024 * 1024;

// ── markdown → DOM (подмножество редактора) ──────────────────────
function inlineToHtml(s) {
  return esc(s)
    .replace(/`([^`]+)`/g, '<code>$1</code>')
    .replace(/\*\*([^*]+)\*\*/g, '<b>$1</b>')
    .replace(/\*([^*]+)\*/g, '<i>$1</i>');
}

function textToHtml(text) {
  const lines = String(text == null ? '' : text).split('\n');
  const parts = [];
  let inList = false, inFence = false;
  for (const ln of lines) {
    if (/^\s*```/.test(ln)) {
      if (inList) { parts.push({block: true, html: '</ul>'}); inList = false; }
      inFence = !inFence;
      parts.push({block: false, html: esc(ln)});
      continue;
    }
    if (inFence) { parts.push({block: false, html: esc(ln)}); continue; }
    const m = /^[-*]\s+(.*)$/.exec(ln);
    if (m) {
      if (!inList) { parts.push({block: true, html: '<ul>'}); inList = true; }
      parts.push({block: true, html: '<li>' + inlineToHtml(m[1]) + '</li>'});
      continue;
    }
    if (inList) { parts.push({block: true, html: '</ul>'}); inList = false; }
    parts.push({block: false, html: inlineToHtml(ln)});
  }
  if (inList) parts.push({block: true, html: '</ul>'});
  // Граница между строками — всегда <br>, КРОМЕ границы перед
  // блоком списка: там перевод строки восстановит сам <li> при чтении.
  // Симметрия с serialize обязательна до байта: иначе пустая строка
  // рядом со списком то теряется, то появляется лишняя.
  let html = '';
  for (let i = 0; i < parts.length; i++) {
    const p = parts[i];
    const isLi = p.html === '<ul>' || p.html.startsWith('<li>');
    if (i > 0 && !isLi && p.html !== '</ul>') html += '<br>';
    html += p.html;
  }
  return html;
}

// Сырой текст в DOM: НИЧЕГО не разбираем. У чанка без md режим показа —
// текст один в один, и редактор обязан показывать тоже буквально. Иначе
// парсер сам создавал <b>/<li> из звёздочек и дефисов в сыром тексте,
// serialize видел в них «оформление от пользователя» и холостое «ок» молча
// переводило сообщение в markdown — символы исчезали из вида.
function rawToHtml(text) {
  return esc(String(text == null ? '' : text)).split('\n').join('<br>');
}

function factory() {
  const node = document.createElement('div');
  node.className = 'ctrl-composer';
  const body = document.createElement('div');
  body.className = 'ctrl-composer__body';
  body.contentEditable = 'true';
  body.spellcheck = false;
  node.appendChild(body);
  const ph = document.createElement('div');
  ph.className = 'ctrl-composer__ph';
  node.appendChild(ph);

  const map = new Map();          // id → чанк (полезная нагрузка не в DOM)
  // Крутилки загрузки по id атома: единый контрол ожидания вместо своего
  // ::after-колесика — вид ожидания правится в одном месте на всю либу.
  const spins = new Map();
  const blobs = new Set();        // созданные нами blob-URL — отзывать на замене
  // Шаблон текстового чанка: всё, кроме самого текста. У бинарных чанков
  // нагрузка лежит в map по id, а у текста адреса нет — флаги храним отдельно.
  let textProto = {};
  let protoTaken = false;
  let opts = null, input = null, rich = true;
  let sel = {start: 0, length: 0};
  let composing = false;
  let menuIds = null;
  let editRevision = 0;
  const clipboardStatus = document.createElement('span');
  clipboardStatus.setAttribute('role', 'status');
  clipboardStatus.hidden = true;
  node.append(clipboardStatus);
  let dragDepth = 0;              // dragleave врёт на дочерних узлах — считаем
  let dragAtom = null;            // свой атом в полёте: перенос делаем сами

  // ── Единицы: символ = 1, атом = 1, <br> = 1 ──
  function units() {
    const out = [];
    let acc = 0;
    (function each(root) {
      for (const ch of root.childNodes) {
        if (ch.nodeType === 3) {
          const len = ch.nodeValue.length;
          out.push({node: ch, kind: 'text', len, start: acc}); acc += len;
        } else if (ch.nodeType === 1) {
          if (ch.classList.contains(ATOM)) { out.push({node: ch, kind: 'atom', len: 1, start: acc}); acc += 1; }
          else if (ch.tagName === 'BR')    { out.push({node: ch, kind: 'br',   len: 1, start: acc}); acc += 1; }
          else each(ch);
        }
      }
    })(body);
    out.total = acc;
    return out;
  }

  function pointToUnit(us, n, off) {
    if (!n) return 0;
    if (n.nodeType === 3) {
      const e = us.find((u) => u.node === n);
      return e ? e.start + Math.min(off, e.len) : 0;
    }
    const ref = n.childNodes[off];
    if (ref) {
      for (const u of us) {
        if (u.node === ref || ref.contains(u.node)) return u.start;
      }
    }
    // Точка за последним ребёнком: конец последней единицы внутри n.
    let last = null;
    for (const u of us) if (n.contains(u.node)) last = u;
    return last ? last.start + last.len : us.total;
  }

  function unitToPoint(us, idx) {
    if (idx <= 0) return {node: body, offset: 0};
    for (const u of us) {
      if (idx > u.start && idx < u.start + u.len) {
        if (u.kind === 'text') return {node: u.node, offset: idx - u.start};
        // атом/br неделимы — прижимаем к дальней границе
        const p = u.node.parentNode;
        return {node: p, offset: Array.prototype.indexOf.call(p.childNodes, u.node) + 1};
      }
      if (idx === u.start) {
        if (u.kind === 'text') return {node: u.node, offset: 0};
        const p = u.node.parentNode;
        return {node: p, offset: Array.prototype.indexOf.call(p.childNodes, u.node)};
      }
    }
    const l = us[us.length - 1];
    if (!l) return {node: body, offset: 0};
    if (l.kind === 'text') return {node: l.node, offset: l.len};
    const p = l.node.parentNode;
    return {node: p, offset: Array.prototype.indexOf.call(p.childNodes, l.node) + 1};
  }

  // Выделение рисуется ПОД атомами (у них свой фон и user-select: none),
  // поэтому помечаем попавшие в выделение и кладём плёнку сверху (CSS).
  function markSelectedAtoms() {
    const s = window.getSelection();
    const r = (s && s.rangeCount) ? s.getRangeAt(0) : null;
    const live = !!r && !r.collapsed && body.contains(r.commonAncestorContainer);
    for (const el of body.querySelectorAll('.' + ATOM)) {
      if (live && r.intersectsNode(el)) el.dataset.sel = '';
      else el.removeAttribute('data-sel');
    }
  }

  function readSel() {
    const s = window.getSelection();
    if (!s || s.rangeCount === 0) return null;
    const r = s.getRangeAt(0);
    if (!body.contains(r.startContainer) || !body.contains(r.endContainer)) return null;
    const us = units();
    const a = pointToUnit(us, r.startContainer, r.startOffset);
    const b = pointToUnit(us, r.endContainer, r.endOffset);
    return {start: Math.min(a, b), length: Math.abs(b - a)};
  }

  function writeSel(start, len) {
    const us = units();
    const p1 = unitToPoint(us, Math.max(0, start));
    const p2 = unitToPoint(us, Math.max(0, start + Math.max(0, len)));
    const r = document.createRange();
    try {
      r.setStart(p1.node, p1.offset);
      r.setEnd(p2.node, p2.offset);
    } catch (_) { return; }
    const s = window.getSelection();
    s.removeAllRanges();
    s.addRange(r);
  }

  // ── DOM → чанки ──
  function serialize(root) {
    const out = [];
    let buf = '';
    // В содержимом есть оформление (жирный, курсив, моноширинный, список)?
    // markdown — инвариант, поэтому флаг включать не надо — но если чанк был
    // сырым, а пользователь поставил оформление, сырой режим надо снять:
    // иначе разметка покажется звёздочками.
    let fmt = false;
    const flush = () => {
      if (!buf.length) return;
      out.push(Object.assign({}, textProto, {type: 'text', text: buf}));
      buf = '';
    };
    (function walk(n) {
      for (const ch of n.childNodes) {
        if (ch.nodeType === 3) { buf += ch.nodeValue; continue; }
        if (ch.nodeType !== 1) continue;
        const t = ch.tagName;
        if (ch.classList.contains(ATOM)) {
          flush();
          const c = map.get(ch.dataset.chunkId);
          // Записи может не быть, если атом приехал извне и ремонт ещё не
          // прошёл (или сериализуем клон выделения). Собираем из DOM, а не
          // выбрасываем молча: поле и getChunks расходиться не имеют права.
          if (c) out.push(c);
          else {
            const im = ch.querySelector('img');
            const rec = {id: ch.dataset.chunkId || '', type: ch.dataset.kind || 'bin'};
            if (im) rec.src = im.getAttribute('src') || '';
            out.push(rec);
          }
          continue;
        }
        if (t === 'BR') { buf += '\n'; continue; }
        // Нормализация НА ЧТЕНИИ: браузер даёт то <b>, то <strong>.
        if (t === 'B' || t === 'STRONG') { fmt = true; buf += '**'; walk(ch); buf += '**'; continue; }
        if (t === 'I' || t === 'EM')     { fmt = true; buf += '*';  walk(ch); buf += '*';  continue; }
        if (t === 'CODE')                { fmt = true; buf += '`';  walk(ch); buf += '`';  continue; }
        if (t === 'LI') {
          // Перевод строки перед пунктом — БЕЗУСЛОВНЫЙ (кроме самого начала).
          // Условие «если не кончается на \n» съедало пустую строку перед списком
          // и склеивало два соседних списка в один.
          if (buf) buf += '\n';
          buf += '- '; walk(ch);
          fmt = true;
          continue;
        }
        if (t === 'UL' || t === 'OL') {
          // Сам список перевода не даёт — его даёт каждый <li> безусловно.
          // Иначе два писателя на одну границу и появляется лишняя пустая строка.
          walk(ch);
          continue;
        }
        if (t === 'DIV' || t === 'P') {
          if (buf && !buf.endsWith('\n')) buf += '\n';
          walk(ch);
          continue;
        }
        walk(ch);
      }
    })(root);
    flush();
    // Оформление от пользователя снимает сырой режим.
    if (fmt) for (const c of out) if (c.type === 'text') delete c.raw;
    // Пустые участки наружу не отдаём.
    return out.filter((c) => c.type !== 'text' || c.text.length > 0);
  }

  function atomHtml(src, stamped) {
    // НЕ мутируем чужой объект: в него могла приехать константа, лежащая ещё
    // в сотнях сообщений ленты — штамп идентичности утёк бы наружу и все
    // картинки переписки получили бы один id, то есть ОДИН ключ банка (§16).
    const ch = Object.assign({}, src);
    // В черновике хранится File. Локальный URL живёт ровно до смены
    // содержимого. При переносе в другой экземпляр выдаём свежий URL.
    // Показываем только в img, никогда не открываем его как страницу.
    if (ch.type === 'image' && ch.file instanceof Blob && (!ch.src || ch.src.startsWith('blob:')) && !blobs.has(ch.src)) {
      ch.src = URL.createObjectURL(ch.file);
      blobs.add(ch.src);
    }
    let id = ch.id || ('c' + (++uid));
    // Коллизия считается по ЗАНЯТОСТИ id, а не по тождеству объекта: самый
    // частый случай — повторная вставка ТОГО ЖЕ чанка, а такие атомы должны
    // иметь разные ключи, иначе updateChunk попадает только в первый.
    if (map.has(id) || atomNode(id)) {
      const dot = id.lastIndexOf('.');
      const base = dot > 0 ? id.slice(0, dot) : id;
      const ext  = dot > 0 ? id.slice(dot) : '';
      let k = 2;
      while (map.has(base + '~' + k + ext) || atomNode(base + '~' + k + ext)) k++;
      id = base + '~' + k + ext;
    }
    ch.id = id;
    map.set(id, ch);
    if (stamped) stamped.push(ch);
    const busy = ch.loading ? ' data-loading=""' : ch.failed ? ' data-failed=""' : '';
    if (isImage(ch)) {
      return `<span class="${ATOM}" contenteditable="false" data-chunk-id="${esc(id)}" ` +
             `data-kind="image"${busy}><img src="${esc(ch.src || '')}" alt=""></span>`;
    }
    return `<span class="${ATOM}" contenteditable="false" data-chunk-id="${esc(id)}" ` +
           `data-kind="${esc(ch.type || 'bin')}"${busy}>${esc(id)}</span>`;
  }

  const atomNode = (id) => body.querySelector('.' + ATOM + '[data-chunk-id="' + CSS.escape(id) + '"]');

  // Состояние загрузки атома — единой крутилкой. Она же показывает долю,
  // если внешний слой её сообщил (chunk.progress); иначе неопределённый режим.
  function syncSpin(id, ch, el) {
    const has = spins.get(id);
    if (!ch || !ch.loading) {
      if (has) { Spinner.release(has); spins.delete(id); }
      if (el) el.removeAttribute('data-loading');
      return;
    }
    if (!el) return;
    el.dataset.loading = '';
    const val = ch.progress == null ? null : ch.progress;
    if (has) { has.update({value: val}); return; }
    const sp = Spinner.lease();
    sp.node.classList.add('ctrl-composer__spin');
    sp.mount(el, {value: val, size: 10});
    spins.set(id, sp);
  }

  // Догоняем крутилки после любой сборки DOM: атомы могли приехать через
  // setChunks, вставку или ремонт чужого содержимого.
  function syncAllSpins() {
    for (const [id, sp] of spins) {
      const ch = map.get(id);
      if (!ch || !ch.loading || !atomNode(id)?.contains(sp.node)) { Spinner.release(sp); spins.delete(id); }
    }
    for (const el of body.querySelectorAll('.' + ATOM + '[data-loading]')) {
      const id = el.dataset.chunkId;
      if (id) syncSpin(id, map.get(id), el);
    }
  }

  function dropBlobs() {
    for (const u of blobs) URL.revokeObjectURL(u);
    blobs.clear();
  }

  // Файл → предварительный чанк. Контрол не знает таксономию системы: бинарный
  // чанк это байты плюс ПОДСКАЗКА о типе, поэтому ровно два вида — image и blob.
  // Сырой File отдаётся наружу: загрузку в ядро делает внешний слой, а потом
  // докладывает результат через updateChunk.
  function chunkFromFile(f) {
    const img = /^image\//.test(f.type || '');
    const heavy = f.size > COMPOSER_THUMB_MAX_BYTES;
    const ch = {
      // Имя на языке момента вставки (В-2): это id чанка, после смены языка
      // не переименовывается. Номер — строкой, без разделителей разрядов.
      id: f.name || Texts.t('composer.fileName', {n: String(++uid)}),
      // Тяжёлая картинка едет плашкой: тип подсказки сохраняем в mime,
      // а рисуем не эскизом — внешний слой сам решит, что с ней делать.
      type: img && !heavy ? 'image' : 'blob',
      mime: f.type || '',
      file: f,
      loading: true,
    };
    return ch;
  }

  // Каретка ПОД КУРСОРОМ, не последнее выделение: иначе файл падает туда, где
  // каретка была до перетаскивания. Имя метода разное в движках.
  //
  // Здесь же единая точка защиты топологии: чанк НЕДЕЛИМ, значит точка
  // вставки не имеет права оказаться ВНУТРИ атома — иначе чанк попадает
  // в чанк. У плашки есть текстовый узел, и caretRangeFromPoint с радостью
  // возвращал точку в нём. Отталкиваем к ближней кромке атома.
  // Одно место на все три пути: предпросмотр каретки, перенос своего
  // атома и сброс файлов.
  function caretAt(x, y) {
    let r = null;
    if (document.caretRangeFromPoint) r = document.caretRangeFromPoint(x, y);
    else if (document.caretPositionFromPoint) {
      const p = document.caretPositionFromPoint(x, y);
      if (p) {
        r = document.createRange();
        r.setStart(p.offsetNode, p.offset);
        r.collapse(true);
      }
    }
    if (!r) return null;
    const c = r.startContainer;
    const host = c.nodeType === 1 ? c : c.parentNode;
    const a = host && host.closest ? host.closest('.' + ATOM) : null;
    if (a && body.contains(a)) {
      const b = a.getBoundingClientRect();
      const out = document.createRange();
      if (x > b.left + b.width / 2) out.setStartAfter(a); else out.setStartBefore(a);
      out.collapse(true);
      return out;
    }
    return r;
  }

  // Ремонт ЧУЖОГО содержимого. Браузер умеет вставить голый <img> сам — при
  // сбросе файла в contenteditable, при вставке, при своём переносе. Такой
  // <img> не наш атом: он без капа высоты (лезет в натуральную величину),
  // без id и без записи в карте, а тащится как картинка (то есть копией).
  //
  // Второй случай — ЧУЖОЙ АТОМ: браузер перенёс span из ДРУГОГО композера
  // (в графе агентов их на экране много). Записи в НАШЕЙ карте нет, и
  // serialize МОЛЧА выбрасывал бы такой атом: в поле виден, а getChunks его
  // не отдаёт. Поэтому удочеряем: собираем чанк из DOM и регистрируем.
  function adopt(el) {
    const id0 = el.dataset.chunkId || '';
    const kind = el.dataset.kind || 'bin';
    const im = el.querySelector('img');
    const ch = {
      id: id0 || ('c' + (++uid)),
      type: kind,
    };
    if (im) ch.src = im.getAttribute('src') || '';
    // Самозанятость — это свобода: atomNode(id) нашёл бы ИМЕННО тот узел,
    // который мы сейчас и заменяем, то есть атом конфликтовал бы с самим
    // собой — и каждый кросс-композерный перенос навешивал бы ещё один ~2
    // (scene.glb → scene~2.glb → scene~2~2.glb), портя и ключ банка, и имя файла.
    // Отцепляем id до штамповки: суффикс только при реальной коллизии
    // с ДРУГИМ жителем.
    el.removeAttribute('data-chunk-id');
    const tmp = document.createElement('span');
    tmp.innerHTML = atomHtml(ch);
    const fresh = tmp.firstChild;
    el.replaceWith(fresh);
    return fresh;
  }

  function normalizeForeign() {
    let changed = false;
    // 1. Голые картинки → атомы.
    for (const im of body.querySelectorAll('img')) {
      const p = im.parentNode;
      if (p && p.classList && p.classList.contains(ATOM)) continue;
      const url = im.getAttribute('src') || '';
      const m = /([^/\\?#]+\.(?:png|jpe?g|gif|webp|bmp|svg))/i.exec(url);
      const tmp = document.createElement('span');
      tmp.innerHTML = atomHtml({
        id: m ? m[1] : Texts.t('composer.pasteName', {n: String(++uid)}),
        type: 'image', src: url,
      });
      im.replaceWith(tmp.firstChild);
      changed = true;
    }
    // 2. Атомы, вложенные в другие атомы — вытащить наружу. Каретка теперь
    // внутрь атома не встаёт, но вложенность может приехать со вставкой
    // извне или из старого содержимого. Модель плоская: чанк в чанке
    // невыразим вовсе.
    for (const el of Array.from(body.querySelectorAll('.' + ATOM + ' .' + ATOM))) {
      const outer = el.parentNode && el.parentNode.closest ? el.parentNode.closest('.' + ATOM) : null;
      if (!outer || !outer.parentNode) continue;
      outer.parentNode.insertBefore(el, outer.nextSibling);
      changed = true;
    }
    // 3. Атомы, которые НЕ являются владельцами своего id — удочерить.
    // Соответствие узел↔id обязано быть один-к-одному. Проверка «знаком ли
    // мне такой id» этого не давала: атом, приехавший из другого композера
    // с таким же id (а в графе агентов они типовые), проходил мимо и начинал
    // молча выдавать себя за чанк получателя — другого типа, с общим ключом
    // банка. Первое вхождение id — владелец, все последующие — самозванцы.
    const seen = new Set();
    for (const el of Array.from(body.querySelectorAll('.' + ATOM))) {
      const id = el.dataset.chunkId;
      const rec = id ? map.get(id) : null;
      // Тип в DOM расходится с типом в карте — это точно не наш житель
      // (ловит случай, когда владелец уже удалён и самозванец один).
      const domKind = el.dataset.kind || 'bin';
      const recKind = rec ? (isImage(rec) ? 'image' : (rec.type || 'bin')) : null;
      if (rec && !seen.has(id) && recKind === domKind) { seen.add(id); continue; }
      const fresh = adopt(el);
      seen.add(fresh.dataset.chunkId);
      changed = true;
    }
    return changed;
  }

  const chunksToHtml = (list, stamped, captureProto) => {
    const src = list || [];
    let html = '';
    for (let i = 0; i < src.length; i++) {
      const ch = src[i];
      if (ch && ch.type === 'text') {
        // Соседние текстовые чанки разделяем переносом: без него слипались
        // в одно слово. Само деление на два чанка в плоском DOM не выразить —
        // при коммите они станут одним.
        if (i > 0 && src[i - 1] && src[i - 1].type === 'text') html += '<br>';
        if (captureProto && !protoTaken) {
          const proto = Object.assign({}, ch);
          delete proto.text;
          delete proto.type;
          textProto = proto;
          protoTaken = true;
        }
        // Разбираем разметку всегда, КРОМЕ явно сырого чанка: markdown —
        // инвариант, raw — исключение. У сырого вставляем буквально — тогда
        // оформление в DOM появляется только по действию пользователя.
        html += !rich || ch.raw ? rawToHtml(ch.text) : textToHtml(ch.text);
      } else {
        html += atomHtml(ch, stamped);
      }
    }
    return html;
  };

  // ── Нативные правки через execCommand сохраняют историю браузера ──
  function restore() {
    if (document.activeElement !== body) body.focus({preventScroll: true});
    if (!readSel()) writeSel(sel.start, sel.length);
  }
  const exec = (cmd, val) => { restore(); document.execCommand(cmd, false, val); };

  function selText() {
    const s = window.getSelection();
    return s && s.rangeCount ? s.getRangeAt(0).toString() : '';
  }

  function closestTag(n, tag) {
    while (n && n !== body) {
      if (n.nodeType === 1 && n.tagName === tag) return n;
      n = n.parentNode;
    }
    return null;
  }

  // Щелчок в рамке мимо тела (полоса отступа, место под чужую кнопку) —
  // как в теле (письмо gui, 02.11.2026). Точку щелчка прижимаем внутрь
  // видимого прямоугольника тела и ставим каретку по ней (caretAt — он же
  // отталкивает от атомов). Фокус не теряется: preventDefault на mousedown.
  // Протяжка из полосы — выделение, как из тела; Shift — расширить.
  // Слушатель — в mount/unmount (правило гайда); на жест — два слушателя
  // document на время протяжки. Чтение раскладки — rect тела на событие.
  const EDGE = 1;
  const caretNear = (x, y) => {
    const b = body.getBoundingClientRect();
    const cx = x < b.left + EDGE ? b.left + EDGE : (x > b.right - EDGE ? b.right - EDGE : x);
    const cy = y < b.top + EDGE ? b.top + EDGE : (y > b.bottom - EDGE ? b.bottom - EDGE : y);
    const r = caretAt(cx, cy);
    return r && body.contains(r.startContainer) ? r : null;
  };
  const onEdgeDown = (e) => {
    if (e.button !== 0 || e.target !== node) return;
    if (body.isContentEditable === false) return;
    e.preventDefault();
    const r = caretNear(e.clientX, e.clientY);
    const ws = window.getSelection();
    if (document.activeElement !== body) body.focus({preventScroll: true});
    if (!r || !ws) return;
    let aN = r.startContainer, aO = r.startOffset;
    if (e.shiftKey && ws.rangeCount && body.contains(ws.anchorNode)) { aN = ws.anchorNode; aO = ws.anchorOffset; }
    ws.setBaseAndExtent(aN, aO, r.startContainer, r.startOffset);
    const move = (ev) => {
      const q = caretNear(ev.clientX, ev.clientY);
      if (q) ws.setBaseAndExtent(aN, aO, q.startContainer, q.startOffset);
    };
    const up = () => {
      document.removeEventListener('mousemove', move, true);
      document.removeEventListener('mouseup', up, true);
    };
    document.addEventListener('mousemove', move, true);
    document.addEventListener('mouseup', up, true);
  };
  // DOM Range не подключён к глобальному Selection. Ни постановка
  // каретки, ни вставка атома не требуют активации чужого редактора.
  function localRange(from, to) {
    const us = units();
    const a = unitToPoint(us, from), b = unitToPoint(us, to);
    const r = document.createRange();
    r.setStart(a.node, a.offset);
    r.setEnd(b.node, b.offset);
    return r;
  }

  function insert(r, html) {
    const tmp = document.createElement('template');
    tmp.innerHTML = html;
    const last = tmp.content.lastChild;
    r.deleteContents();
    if (last) r.insertNode(tmp.content);
    return last;
  }

  function rebuild(list) {
    map.clear();
    textProto = {};
    protoTaken = false;
    body.replaceChildren();
    body.innerHTML = chunksToHtml(list, null, true);
    syncAllSpins();
  }

  function selectedRange() {
    const { start, length } = input.local.selection;
    return localRange(start, start + length);
  }

  function localFormat(name) {
    const tag = { bold: 'b', italic: 'i', mono: 'code', list: 'li', codeblock: 'code' }[name];
    const { start, length } = input.local.selection;
    if (!tag || !length) return;
    input.local.change((a, b) => {
      const r = localRange(a, b);
      const current = closestTag(r.commonAncestorContainer, tag.toUpperCase());
      if (current && current.textContent === r.toString()) current.replaceWith(...current.childNodes);
      else {
        const part = document.createElement(tag);
        part.append(r.extractContents());
        if (tag === 'li') {
          const list = document.createElement('ul');
          list.append(part);
          r.insertNode(list);
        } else r.insertNode(part);
      }
      return b;
    });
    input.local.select(start, start + length);
  }

  const model = {
    rich: () => rich,
    mode(next) {
      if (next === rich) return;
      const list = serialize(body);
      rich = next;
      rebuild(list);
    },
    length: () => units().total,
    parts: () => units().map(u => u.kind === 'text' ? u.node.data : u.kind === 'br' ? '\n' : null),
    range: localRange,
    hit(x, y) {
      const r = caretNear(x, y);
      return r && body.contains(r.startContainer) ? pointToUnit(units(), r.startContainer, r.startOffset) : units().total;
    },
    snapshot: () => serialize(body),
    restore(list) { rebuild(list.map(ch => ch.type === 'text' ? ch : map.get(ch.id) || ch)); },
    replace(a, b, text) {
      const r = localRange(a, b);
      const before = units().total;
      insert(r, rich ? textToHtml(text) : rawToHtml(text));
      body.normalize();
      return b + units().total - before;
    },
    changed() { ctrl._h?.onInput(); },
  };

  let endInset = 0;

  const ctrl = {
    node, body, opts: null,

    mount(host, o) {
      host.appendChild(node);
      live.add(this);
      this.update(o);
      input = composerInput(this, model);

      const onInput = () => {
        editRevision++;
        clipboardStatus.hidden = true;
        if (composing) return;
        normalizeForeign();
        syncAllSpins();
        ph.dataset.on = body.textContent.length === 0 && !body.querySelector('.' + ATOM) ? '' : 'no';
        opts && opts.onChange && opts.onChange();
      };
      const onSelChange = () => {
        if (input?.local) return;
        markSelectedAtoms();
        const s = readSel();
        if (!s) return;
        sel = s;
        opts && opts.onSelectionChange && opts.onSelectionChange(s);
      };
      const onPaste = (e) => {
        e.preventDefault();
        if (input.local) return;
        const dt = e.clipboardData;
        if (!dt) return;
        // Файлы решает СНАРУЖИ: превращение в чанк — не наша забота.
        if (dt.files && dt.files.length && opts && opts.onFiles) { opts.onFiles(dt.files); return; }
        const html = dt.getData('text/html');
        if (html && rich) exec('insertHTML', sanitize(html));
        else exec('insertText', dt.getData('text/plain'));
      };
      const onBeforeInput = (e) => {
        if (e.defaultPrevented || input.local || e.inputType !== 'deleteContentBackward') return;
        const s = window.getSelection();
        if (!s || !s.isCollapsed || !s.rangeCount) return;
        const r = s.getRangeAt(0);
        // Атом удаляется ЦЕЛИКОМ: браузер иначе норовит залезть внутрь.
        let prev = null;
        if (r.startContainer.nodeType === 1 && r.startOffset > 0) {
          prev = r.startContainer.childNodes[r.startOffset - 1];
        } else if (r.startContainer.nodeType === 3 && r.startOffset === 0) {
          prev = r.startContainer.previousSibling;
        }
        if (prev && prev.nodeType === 1 && prev.classList.contains(ATOM)) {
          e.preventDefault();
          const rr = document.createRange();
          rr.selectNode(prev);
          s.removeAllRanges(); s.addRange(rr);
          document.execCommand('delete');
        }
      };
      const onCompStart = () => { composing = true; };
      const onCompEnd   = () => { composing = false; onInput(); };
      // Перенос СВОЕГО атома внутри поля — ПЕРЕМЕЩЕНИЕ, не копия: браузер
      // тащит <img> как копию по умолчанию. Сам перенос делаем МЫ (в onDrop),
      // потому что островок contenteditable="false" браузер либо не перемещает
      // вовсе, либо копирует. Здесь только запоминаем источник.
      const onDragStart = (e) => {
        const a = e.target && e.target.closest && e.target.closest('.' + ATOM);
        if (!a || !e.dataTransfer) return;
        dragAtom = a;
        e.dataTransfer.effectAllowed = 'move';
        // Полезная нагрузка не нужна — перенос делаем мы сами, но без данных
        // некоторые движки не дают drop вовсе.
        try { e.dataTransfer.setData('text/plain', ''); } catch (_) {}
      };
      const onDragEnd = () => { dragAtom = null; };
      const onCtx = (e) => {
        e.preventDefault();
        if (input.local) return;
        const s = readSel();
        if (s) sel = s;
        ContextMenu.open({
          x: e.clientX, y: e.clientY, source: node,
          items: this._menuItems(), onDismiss: input.nativeMenu(),
          onSelect: (id) => this._menuPick(id),
        });
      };
      // Перетаскивание файлов — ПО УМОЛЧАНИЮ ВЫКЛ: при выключенном
      // слушатели не навешиваются вовсе.
      const hasFiles = (dt) => !!dt && Array.prototype.indexOf.call(dt.types || [], 'Files') >= 0;
      // Файловый сброс — по флагу (по умолчанию выкл). Слушатели при этом
      // навешиваются всегда: без них не работал бы перенос своего атома,
      // а это часть редактирования, а не приём файлов извне.
      const filesOn = (dt) => hasFiles(dt) && !!(opts && opts.dnd);
      let caretT = 0;
      const onDragEnter = (e) => {
        if (!filesOn(e.dataTransfer) && !dragAtom) return;
        dragDepth++;
        node.dataset.drop = '';
      };
      const onDragOver = (e) => {
        if (!filesOn(e.dataTransfer) && !dragAtom) return;
        // Гасить на КАЖДОМ событии, иначе drop не придёт вообще.
        e.preventDefault();
        e.dataTransfer.dropEffect = dragAtom ? 'move' : 'copy';
        // Каретка едет под курсор, пока файл ведут над полем — видно, куда
        // упадёт вставка. caretRangeFromPoint — layout-чтение, а событие летит
        // чаще кадра, поэтому не чаще раза в кадр.
        const t = e.timeStamp || performance.now();
        if (t - caretT < 16) return;
        caretT = t;
        const r = caretAt(e.clientX, e.clientY);
        if (r && input.local && body.contains(r.startContainer)) {
          input.local.select(pointToUnit(units(), r.startContainer, r.startOffset));
        } else if (r && body.contains(r.startContainer)) {
          const s = window.getSelection();
          s.removeAllRanges();
          s.addRange(r);
        }
      };
      const onDragLeave = (e) => {
        if (!filesOn(e.dataTransfer) && !dragAtom) return;
        // dragleave врёт: приходит при переходе между дочерними узлами,
        // а внутри живут атомы и эскизы → без счётчика подсветка мерцает.
        if (--dragDepth <= 0) { dragDepth = 0; delete node.dataset.drop; }
      };
      const onDrop = (e) => {
        const dt = e.dataTransfer;
        if (!dt) return;
        // ── Перенос СВОЕГО атома: одним действием ──
        // На браузер полагаться нельзя: островок contenteditable="false" он
        // либо не перемещает вовсе, либо копирует как картинку.
        if (dragAtom && body.contains(dragAtom)) {
          e.preventDefault();
          dragDepth = 0;
          delete node.dataset.drop;
          const src = dragAtom;
          dragAtom = null;
          const r0 = caretAt(e.clientX, e.clientY);
          if (!r0 || !body.contains(r0.startContainer)) return;
          // Сброс внутрь самого себя — ничего не делаем.
          if (src === r0.startContainer || src.contains(r0.startContainer)) return;
          // insertNode СУЩЕСТВУЮЩЕГО узла ПЕРЕМЕЩАЕТ его: DOM сам вынимает
          // узел из старого места. Поэтому дубль невозможен ПО ПОСТРОЕНИЮ,
          // и не нужны ни удаление, ни пересчёт индексов, ни новый id: узел тот
          // же, значит и ключ банка (§16) тот же.
          //
          // Раньше здесь было «удалить и создать заново» двумя execCommand — ради
          // родного undo. Схема из двух операций ломалась три раза по-разному
          // (нет фокуса при первом переносе; движок по-своему удаляет островок;
          // вставка внутрь <li> давала дубль), потому что любая из половин могла
          // сработать частично. Целостность дороже одного шага истории.
          r0.insertNode(src);
          const after = document.createRange();
          after.setStartAfter(src);
          after.collapse(true);
          if (input.local) input.local.select(pointToUnit(units(), after.startContainer, after.startOffset));
          else {
            const s = window.getSelection();
            s.removeAllRanges(); s.addRange(after);
          }
          if (this._h) this._h.onInput();
          return;
        }
        // Файлы берём из files, а если он пуст — из items: при перетаскивании
        // из некоторых источников files приезжает пустым, и тогда браузер
        // вставлял ИМЯ файла текстом — та самая плавающая промашка.
        let raw = dt.files && dt.files.length ? Array.prototype.slice.call(dt.files) : [];
        if (!raw.length && dt.items) {
          raw = Array.prototype.filter.call(dt.items, (it) => it.kind === 'file')
            .map((it) => it.getAsFile()).filter(Boolean);
        }
        if (!opts || !opts.dnd) return;
        // Перехватываем ТОЛЬКО файловый сброс. Свои атомы и текст браузер
        // переносит сам, и карта остаётся согласованной (id в DOM).
        if (!hasFiles(dt) && !raw.length) return;
        e.preventDefault();
        dragDepth = 0;
        delete node.dataset.drop;
        // Каретка под курсором — до вставки (на dragover она уже ехала,
        // но последние пиксели могли быть съедены троттлингом).
        const r = caretAt(e.clientX, e.clientY);
        if (r && input.local && body.contains(r.startContainer)) {
          input.local.select(pointToUnit(units(), r.startContainer, r.startOffset));
        } else if (r && body.contains(r.startContainer)) {
          const s = window.getSelection();
          s.removeAllRanges(); s.addRange(r);
          const cur = readSel();
          if (cur) sel = cur;
        }
        // Папки приходят файлами нулевого размера без типа — отсекаем.
        const list = raw.filter((f) => f.size > 0 || f.type);
        if (list.length === 0) return;
        // Несколько файлов — ОДНА вставка, один undo-шаг.
        // Наружу отдаём ШТАМПОВАННЫЕ клоны: у них те id, по которым работает
        // updateChunk (имя могло получить суффикс при коллизии).
        const stamped = this.replaceSelection(list.map(chunkFromFile));
        opts && opts.onFiles && opts.onFiles(list, stamped);
      };

      body.addEventListener('input', onInput);
      body.addEventListener('paste', onPaste);
      body.addEventListener('beforeinput', onBeforeInput);
      body.addEventListener('compositionstart', onCompStart);
      body.addEventListener('compositionend', onCompEnd);
      body.addEventListener('dragstart', onDragStart);
      body.addEventListener('dragend', onDragEnd);
      // Слушатели сброса навешиваются всегда: без них не работал бы перенос
      // своего атома. Файлы внутри отсечены флагом filesOn.
      node.addEventListener('dragenter', onDragEnter);
      node.addEventListener('dragover',  onDragOver);
      node.addEventListener('dragleave', onDragLeave);
      node.addEventListener('drop',      onDrop);
      node.addEventListener('mousedown', onEdgeDown);
      this._dnd = {onDragEnter, onDragOver, onDragLeave, onDrop};
      body.addEventListener('contextmenu', onCtx);
      // Выделение кэшируем: контекстное меню забирает фокус, браузер роняет
      // Range — и «полужирный» применился бы в пустоту.
      document.addEventListener('selectionchange', onSelChange);
      this._h = {onInput, onSelChange, onPaste, onBeforeInput, onCompStart, onCompEnd, onCtx, onDragStart, onDragEnd};
      onInput();
    },
    update(o) {
      opts = this.opts = Object.assign({}, opts || {}, o || {});
      ph.textContent = opts.placeholder || '';
      if (!input) rich = opts.rich !== false;
      else if ('displayRich' in (o || {}) && !input.active) model.mode(o.displayRich);
      else if ('rich' in (o || {}) && !input.active) model.mode(opts.rich !== false);
      input?.sync();
      if (opts.menu) menuIds = opts.menu;
      // Место справа под чужую кнопку (px): поле держит полосу само, щелчок
      // в ней мимо кнопки — как в теле (см. mousedown выше).
      const ei = +opts.endInset > 0 ? +opts.endInset : 0;
      if (ei !== endInset) {
        endInset = ei;
        if (ei) node.style.setProperty('--comp-end-inset', ei + 'px');
        else node.style.removeProperty('--comp-end-inset');
      }
    },

    // ── Содержимое ──
    setChunks(list) {
      dropBlobs();
      rebuild(list);
      sel = {start: 0, length: 0};
      input?.local?.reset();
      this._h?.onInput();
    },
    setLocked(value) { input?.setLocked(value); },
    endEditing() { input?.release(); },
    canEdit(key) { return !input || input.can(key); },
    get editingPointer() { return input?.owner; },
    get rich() { return rich; },
    getChunks() { return serialize(body); },
    retainsAtom(id) {
      return !!input?.local?.retains(list => list.some(ch => ch.type !== 'text' && ch.id === id));
    },
    getLength() { return units().total; },

    // Подменить нагрузку чанка, НЕ трогая DOM-структуру. Загрузка файла в ядро
    // идёт секунды, и в это время пользователь продолжает печатать. Доклад
    // через setChunks пересобрал бы поле: каретка в начало, а вся история
    // правок умирает (присваивание содержимого браузер в undo не пишет).
    // Этим же снимается колёсико: состояние загрузки — такой же патч.
    updateChunk(id, patch) {
      const ch = map.get(id);
      if (!ch) return false;
      Object.assign(ch, patch || {});
      const el = atomNode(id);
      if (!el) return true;
      syncSpin(id, ch, el);
      el.toggleAttribute('data-failed', !!ch.failed);
      const img = el.querySelector('img');
      if (img && ch.src && img.getAttribute('src') !== ch.src) img.setAttribute('src', ch.src);
      if (!img && !isImage(ch)) {
        // Подпись атома — данные (id/тип); текст либы только когда их нет,
        // такой атом помечен и переписывается при смене языка.
        const own = ch.id || ch.type;
        const label = own || Texts.t('composer.atom');
        if (own) delete el.dataset.defLabel; else el.dataset.defLabel = '';
        if (el.textContent !== label) el.textContent = label;
      }
      return true;
    },

    // ── Выделение ──
    getSelection() { return input?.local?.selection || readSel() || sel; },
    setSelection(start, length) {
      if (input?.local) return input.local.select(start, start + (length || 0));
      sel = {start: start | 0, length: length | 0};
      restore();
      writeSel(sel.start, sel.length);
    },
    getSelectedChunks() {
      if (input?.local) return serialize(selectedRange().cloneContents());
      const s = window.getSelection();
      if (!s || !s.rangeCount) return [];
      const r = s.getRangeAt(0);
      if (!body.contains(r.commonAncestorContainer)) return [];
      const tmp = document.createElement('div');
      tmp.appendChild(r.cloneContents());
      return serialize(tmp);
    },
    // Базовая операция: вставка это replaceSelection([ch]).
    // Возвращает штампованные клоны — именно их id знает updateChunk.
    //
    // Вставляем УЗЛАМИ, а не через execCommand('insertHTML'): тот —
    // санитайзер, и в контексте <li> он выбрасывал span атома, оставляя
    // один его текст — чанк превращался в буквы. Теперь у нас ОДИН примитив
    // вставки атома на все пути (вставка, сброс файлов, перенос) — DOM.
    // Цена та же, что у переноса: шаг не попадает в родной undo.
    replaceSelection(chunks, {preserveFocus = false} = {}) {
      const stamped = [];
      if (input?.local) {
        input.local.change((a, b) => {
          const before = units().total;
          insert(localRange(a, b), chunksToHtml(chunks, stamped));
          return b + units().total - before;
        });
        return stamped;
      }
      if (preserveFocus && document.activeElement !== body) {
        const end = units().total;
        insert(localRange(end, end), chunksToHtml(chunks, stamped));
        this._h?.onInput();
        return stamped;
      }
      restore();
      const s = window.getSelection();
      if (!s || !s.rangeCount) return [];
      const r = s.getRangeAt(0);
      if (!body.contains(r.startContainer)) return [];
      const last = insert(r, chunksToHtml(chunks, stamped));
      if (last) {
        const after = document.createRange();
        after.setStartAfter(last);
        after.collapse(true);
        s.removeAllRanges();
        s.addRange(after);
      }
      if (this._h) this._h.onInput();
      return stamped;
    },
    insertChunk(ch) { return this.replaceSelection([ch])[0] || null; },

    // ── Оформление ──
    queryFormat() {
      if (input?.local) {
        const target = selectedRange().commonAncestorContainer;
        const has = tag => !!closestTag(target, tag);
        return {bold: has('B') || has('STRONG'), italic: has('I') || has('EM'), mono: has('CODE'), list: has('LI')};
      }
      const q = (c) => { try { return document.queryCommandState(c); } catch (_) { return false; } };
      const s = window.getSelection();
      let mono = false;
      if (s && s.rangeCount) {
        const a = closestTag(s.anchorNode, 'CODE');
        const b = closestTag(s.focusNode, 'CODE');
        mono = (a && b) ? true : ((a || b) ? 'mixed' : false);
      }
      return {bold: q('bold'), italic: q('italic'), mono, list: q('insertUnorderedList')};
    },
    applyFormat(name, on) {
      if (!rich) return;
      if (input?.local) return localFormat(name);
      if (name === 'bold')   { exec('bold');   return; }
      if (name === 'italic') { exec('italic'); return; }
      if (name === 'list')   { exec('insertUnorderedList'); return; }
      if (name === 'mono') {
        const t = (restore(), selText());
        // insertHTML участвует в родном undo — в отличие от своей хирургии.
        exec('insertHTML', on === false ? esc(t) : '<code>' + esc(t) + '</code>');
        return;
      }
      if (name === 'codeblock') {
        // Обходной путь: ТЕКСТОВЫЕ огородки, а не <pre>. Редактор о блоке не
        // знает, круговорот гарантирован по построению, перехватов клавиш ноль.
        const t = (restore(), selText());
        exec('insertText', '```\n' + t + '\n```');
        return;
      }
    },
    undo() { if (input?.local) input.local.undo(); else exec('undo'); },
    redo() { if (input?.local) input.local.redo(); else exec('redo'); },

    // ── Контекстное меню (состав — снаружи) ──
    setMenu(ids) { menuIds = ids && ids.length ? ids : null; },
    _menuItems() {
      const f = this.queryFormat();
      const selection = this.getSelection();
      const clipboard = ['cut', 'copy', 'paste'].map(id => ({
        id, label: Texts.t('composer.' + id), shortcut: (MAC ? '⌘' : 'Ctrl+') + {cut: 'X', copy: 'C', paste: 'V'}[id],
        disabled: id !== 'paste' && !selection.length,
      }));
      const history = [
        {id: 'undo', label: Texts.t('composer.undo'), shortcut: SC.undo},
        {id: 'redo', label: Texts.t('composer.redo'), shortcut: SC.redo},
      ];
      const formatting = !rich ? [] : [
        {id: 'bold',      label: Texts.t('composer.bold'),      shortcut: SC.bold, checked: f.bold},
        {id: 'italic',    label: Texts.t('composer.italic'),    shortcut: SC.italic, checked: f.italic},
        {id: 'mono',      label: Texts.t('composer.mono'),      checked: f.mono},
        {id: 'list',      label: Texts.t('composer.list'),      checked: f.list},
        {id: 'codeblock', label: Texts.t('composer.codeblock')},
      ];
      const groups = [clipboard, formatting, history]
        .map(group => menuIds ? group.filter(it => menuIds.includes(it.id)) : group);
      return groups.filter(group => group.length)
        .flatMap((group, i) => i ? [{id: 'divider:' + i, kind: 'divider'}, ...group] : group);
    },
    async _clipboard(id) {
      restore();
      const selection = this.getSelection(), revision = editRevision;
      const current = () => opts && revision === editRevision && document.activeElement === body && !input.local;
      const apply = (command, value) => {
        if (!current()) return;
        this.setSelection(selection.start, selection.length);
        exec(command, value);
      };
      try {
        if (id !== 'paste' && document.execCommand(id)) return;
        if (id === 'paste') {
          const clipboard = navigator.clipboard;
          if (rich && clipboard?.read) {
            let items;
            try { items = await clipboard.read(); } catch (_) { /* обычный текст может иметь отдельное разрешение */ }
            const html = items?.find(item => item.types.includes('text/html'));
            if (html) {
              const text = await (await html.getType('text/html')).text();
              apply('insertHTML', sanitize(text));
              return;
            }
          }
          apply('insertText', await clipboard.readText());
        } else {
          await navigator.clipboard.writeText(selText());
          if (id === 'cut') apply('delete');
        }
      } catch (_) {
        if (current()) {
          clipboardStatus.textContent = Texts.t('composer.clipboardUnavailable');
          clipboardStatus.hidden = false;
        }
      }
    },
    _menuPick(id) {
      if (id === 'copy' || id === 'cut' || id === 'paste') return this._clipboard(id);
      if (id === 'undo') return this.undo();
      if (id === 'redo') return this.redo();
      const f = this.queryFormat();
      this.applyFormat(id, f[id] === true ? false : true);
    },

    // Смена языка: атомы без своей подписи. Меню собирается в момент открытия,
    // а открытое закрывает ContextMenu сам (В-3). Placeholder — текст хозяина.
    _relabel() {
      const s = Texts.t('composer.atom');
      for (const el of body.querySelectorAll('.' + ATOM + '[data-def-label]')) {
        if (el.textContent !== s) el.textContent = s;
      }
    },

    unmount() {
      input?.close();
      input = null;
      live.delete(this);
      editRevision++;
      clipboardStatus.hidden = true;
      const h = this._h;
      if (h) {
        body.removeEventListener('input', h.onInput);
        body.removeEventListener('paste', h.onPaste);
        body.removeEventListener('beforeinput', h.onBeforeInput);
        body.removeEventListener('compositionstart', h.onCompStart);
        body.removeEventListener('compositionend', h.onCompEnd);
        body.removeEventListener('dragstart', h.onDragStart);
        body.removeEventListener('dragend', h.onDragEnd);
        body.removeEventListener('contextmenu', h.onCtx);
        document.removeEventListener('selectionchange', h.onSelChange);
        this._h = null;
      }
      const d = this._dnd;
      if (d) {
        node.removeEventListener('dragenter', d.onDragEnter);
        node.removeEventListener('dragover',  d.onDragOver);
        node.removeEventListener('dragleave', d.onDragLeave);
        node.removeEventListener('drop',      d.onDrop);
        node.removeEventListener('mousedown', onEdgeDown);
        this._dnd = null;
      }
      if (node.parentNode) node.parentNode.removeChild(node);
    },

    reset() {
      this.unmount();
      opts = this.opts = null;
      body.contentEditable = 'true';
      dropBlobs();
      map.clear();
      for (const sp of spins.values()) Spinner.release(sp);
      spins.clear();
      body.innerHTML = '';
      ph.textContent = '';
      textProto = {};
      protoTaken = false;
      delete ph.dataset.on;
      delete node.dataset.drop;
      dragDepth = 0;
      dragAtom = null;
      sel = {start: 0, length: 0};
      composing = false;
      menuIds = null;
      node.removeAttribute('style');
    },
  };
  return ctrl;
}

Pool.define('composer', factory);

export const Composer = {
  lease() { return Pool.lease('composer'); },
  release(c) { Pool.release('composer', c); },
};
