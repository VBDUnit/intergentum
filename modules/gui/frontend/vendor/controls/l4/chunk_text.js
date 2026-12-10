// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// TextChunk — комплекс типа «текст»: измеритель + просмотрщик (M3 шаг 3).
// Единственный комплекс, который либа привозит сама, потому что на нём
// висит стрим-путь.
//
// ИЗМЕРИТЕЛЬ. Контрактное требование реестра: назвать высоту БЕЗ монтирования,
// иначе окно не построить. Для текста точная арифметика недостижима (ресерч:
// canvas↔DOM расходятся на эмодзи и кластерах, точки переноса не совпадают
// даже между платформами одного движка), поэтому здесь ОЦЕНКА, и она честно
// названа оценкой. Истину для смонтированной строки даёт DOM — Reel её и
// читает. Оценка нужна для трёх вещей: засев высот нового окна, вес, LOD.
//
// Ключевой инвариант из ресерча: line-height ФИКСИРОВАН в целых px, поэтому
// нестабильность метрик шрифта с fallback на высоту не влияет. Считать высоту
// заранее контрол НЕ обязан и не умеет: Reel читает её из DOM, а для ещё не
// смонтированных берёт среднюю по окну.

import {Pool}       from '../l1/pool.js';
import {ChunkState} from '../l1/state_bank.js';
import {Ticker} from '../l1/ticker.js';
import {Texts}  from '../l1/texts.js';
import {Tooltip} from './tooltip.js';

// ── Markdown: построчный блочный разбор + инлайны ─────────────────
// Подмножество выбрано по принципу «что не ломает строчную модель»:
// инлайны не меняют высоту строки при фиксированном line-height, блок кода
// построчный. Таблиц НЕТ и не будет — это отдельный комплекс типа.
//
// Незакрытый блок рендерится как ОТКРЫТЫЙ до конца текста: ``` без пары —
// код до хвоста. Закрытие ре-рендерит хвостовой блок, а не всё сообщение.

const INLINE = [
  // [текст](ссылка) — ссылка работает. Внешний адрес — вопрос и новая
  // вкладка; внутренний — обычный переход. Фронтенд восстанавливается
  // при переоткрытии, так что навигация его не убивает.
  {re: /\[([^\]]+)\]\(([^)\s]+)\)/g, tag: 'span', cls: 'md-link', href: 2},
  {re: /`([^`]+)`/g,       tag: 'code', cls: 'md-code'},
  {re: /\*\*([^*]+)\*\*/g, tag: 'strong', cls: null},
  {re: /\*([^*]+)\*/g,     tag: 'em', cls: null},
];

// Смещения: адрес попадания — его ПОЗИЦИЯ в ИСХОДНОМ тексте чанка, а не
// порядковый номер при отрисовке. Номер был непригоден по устройству:
// findInText считает по исходному тексту, а рисуется РАЗОБРАННЫЙ — маркеры
// складок и md-синтаксис срезаны, то есть два счётчика расходятся и оранжевый
// маркер садится не на то вхождение. Со смещением адрес абсолютен и от
// порядка отрисовки не зависит.
//
// map — число (базовое смещение непрерывного куска), функция (локальная →
// абсолютная) или null — когда адрес восстановить нельзя (ячейки таблицы):
// там подсветка есть, а маркера текущего нет.
function absFn(map) {
  if (typeof map === 'function') return map;
  if (typeof map === 'number') return (l) => map + l;
  return null;
}
const shiftAbs = (fn, d) => (fn ? (l) => fn(d + l) : null);

// Карта для склеенных через '\n' строк с известными абсолютными смещениями:
// у цитат и списков у каждой строки срезан свой префикс, одним базовым
// смещением не обойтись.
function linesMap(lines, offs) {
  if (!offs) return null;
  const starts = new Array(lines.length);
  let p = 0;
  for (let i = 0; i < lines.length; i++) { starts[i] = p; p += lines[i].length + 1; }
  return (local) => {
    for (let i = lines.length - 1; i >= 0; i--) {
      if (local >= starts[i]) return offs[i] + (local - starts[i]);
    }
    return offs[0] + local;
  };
}

function inlineInto(el, text, map) {
  const abs = absFn(map);
  // Один проход: ищем ближайшее совпадение среди правил, остальное — текст.
  let rest = text;
  let done = 0;                       // сколько съедено от начала text
  while (rest) {
    let best = null;
    for (const rule of INLINE) {
      rule.re.lastIndex = 0;
      const m = rule.re.exec(rest);
      if (m && (!best || m.index < best.m.index)) best = {rule, m};
    }
    if (!best) { markInto(el, rest, shiftAbs(abs, done)); return; }
    const {rule, m} = best;
    if (m.index > 0) markInto(el, rest.slice(0, m.index), shiftAbs(abs, done));
    const node = document.createElement(rule.tag);
    if (rule.cls) node.className = rule.cls;
    // Содержимое сдвинуто на длину открывающего маркера.
    const inner = m[0].indexOf(m[1]);
    markInto(node, m[1], shiftAbs(abs, done + m.index + (inner < 0 ? 0 : inner)));
    if (rule.href && m[rule.href]) {
      node.dataset.href = m[rule.href];
      node.title = m[rule.href];
      node.setAttribute('role', 'link');
      node.tabIndex = 0;
    }
    el.appendChild(node);
    done += m.index + m[0].length;
    rest = rest.slice(m.index + m[0].length);
  }
}

// Подсветка искомого внутри текстового узла. Заменяет прямое
// appendChild(TextNode) во всех путях разметки, поэтому работает и внутри
// жирного, и в списках, и в таблицах, и в сыром тексте — без отдельной
// ветки на каждый вид блока.
function markInto(el, text, map) {
  if (!HL || !HL.text) { el.appendChild(document.createTextNode(text)); return; }
  const abs = absFn(map);
  const needle = String(HL.text);
  const hay = HL.caseSensitive ? text : text.toLowerCase();
  const pat = HL.caseSensitive ? needle : needle.toLowerCase();
  const isWord = (ch) => /[\p{L}\p{N}_]/u.test(ch);
  let from = 0;
  for (;;) {
    const at = hay.indexOf(pat, from);
    if (at < 0) break;
    if (HL.wholeWord) {
      const b = at > 0 ? text[at - 1] : ' ';
      const a = at + pat.length < text.length ? text[at + pat.length] : ' ';
      if (isWord(b) || isWord(a)) { from = at + 1; continue; }
    }
    if (at > from) el.appendChild(document.createTextNode(text.slice(from, at)));
    const mk = document.createElement('mark');
    mk.className = 'md-hl';
    // Текущее попадание — отдельным видом: жёлтых на экране десятки, и без
    // этого непонятно, к какому именно приехали кнопки вверх/вниз.
    // Сравнение по АБСОЛЮТНОМУ смещению в исходном тексте.
    if (abs && HL.curChunk === HLCHUNK && HL.curStart === abs(at)) mk.dataset.cur = '';
    mk.textContent = text.slice(at, at + needle.length);
    el.appendChild(mk);
    from = at + needle.length;
  }
  if (from < text.length) el.appendChild(document.createTextNode(text.slice(from)));
}

// Внешний адрес — другой origin. Относительные и своего origin — внутренние.
export function isExternalHref(href) {
  try {
    const u = new URL(href, location.href);
    if (u.protocol !== 'http:' && u.protocol !== 'https:') return true;
    return u.origin !== location.origin;
  } catch (_) { return true; }
}

// Дефолтное открытие. Клиент перекрывает через opts.onLink.
function openHref(href) {
  if (isExternalHref(href)) {
    // Текст берётся в момент щелчка — на текущем языке, переписывать нечего.
    const ok = window.confirm(Texts.t('text.externalLink', {href: String(href)}));
    if (!ok) return;
    window.open(href, '_blank', 'noopener,noreferrer');
    return;
  }
  // Внутренний — обычный переход в текущем окне: фронтенду всё равно,
  // сколько раз его открыли и закрыли — он восстанавливается.
  location.href = href;
}

// Блоки: возвращает массив {type, lines, offs} — стабильные блоки плюс последний,
// возможно незакрытый. Для стрима перерисовывается только последний.
// offs — абсолютное смещение каждой СОДЕРЖАТЕЛЬНОЙ строки в исходном тексте
// чанка (уже за вычетом срезанного префикса вроде '> ' или '- ') — именно оно
// даёт абсолютный адрес попадания.
function splitBlocks(text, base) {
  const out = [];
  const lines = String(text == null ? '' : text).split('\n');
  const b0 = base | 0;
  // Абсолютное начало каждой строки.
  const lo = new Array(lines.length);
  for (let k = 0, p = b0; k < lines.length; k++) { lo[k] = p; p += lines[k].length + 1; }
  let i = 0;
  while (i < lines.length) {
    const ln = lines[i];
    if (ln.startsWith('```')) {
      const body = [], offs = [];
      let closed = false;
      i++;
      while (i < lines.length) {
        if (lines[i].startsWith('```')) { closed = true; i++; break; }
        offs.push(lo[i]); body.push(lines[i++]);
      }
      out.push({type: 'code', lines: body, offs, open: !closed});
      continue;
    }
    if (/^#{1,3}\s/.test(ln)) {
      const m = /^#{1,3}\s/.exec(ln);
      out.push({type: 'h', level: ln.indexOf(' '),
                lines: [ln.slice(m[0].length)], offs: [lo[i] + m[0].length]});
      i++; continue;
    }
    if (/^>\s?/.test(ln)) {
      const body = [], offs = [];
      while (i < lines.length && /^>\s?/.test(lines[i])) {
        const mm = /^>\s?/.exec(lines[i]);
        offs.push(lo[i] + mm[0].length);
        body.push(lines[i++].slice(mm[0].length));
      }
      out.push({type: 'quote', lines: body, offs});
      continue;
    }
    if (/^[-*+]\s/.test(ln)) {
      const body = [], offs = [];
      while (i < lines.length && /^[-*+]\s/.test(lines[i])) {
        const mm = /^[-*+]\s/.exec(lines[i]);
        offs.push(lo[i] + mm[0].length);
        body.push(lines[i++].slice(mm[0].length));
      }
      out.push({type: 'ul', lines: body, offs});
      continue;
    }
    // Таблица: строки с вертикальными чертами. Строка-разделитель
    // |---|---| отмечает шапку и в вывод не идёт.
    if (ln.indexOf('|') !== -1 && /^\s*\|?.*\|/.test(ln)) {
      const rows = [];
      let head = false;
      while (i < lines.length && lines[i].indexOf('|') !== -1) {
        const raw = lines[i++];
        if (/^\s*\|?[\s:|-]+\|?\s*$/.test(raw) && rows.length === 1) { head = true; continue; }
        rows.push(raw.replace(/^\s*\|/, '').replace(/\|\s*$/, '').split('|').map(s => s.trim()));
      }
      out.push({type: 'table', rows, head});
      continue;
    }
    const body = [], offs = [];
    while (i < lines.length && lines[i] !== '' && !lines[i].startsWith('```') &&
           !/^#{1,3}\s/.test(lines[i]) && !/^>\s?/.test(lines[i]) && !/^[-*+]\s/.test(lines[i])) {
      offs.push(lo[i]); body.push(lines[i++]);
    }
    if (body.length) out.push({type: 'p', lines: body, offs});
    else i++;
  }
  return out;
}

function renderBlock(b) {
  if (b.type === 'table') {
    // Таблица НЕ растягивает пузырь: ячейки переносят текст (chunk_text.css).
    // Высота оценивается грубо (строк × line-height) —
    // точность не нужна: оценка только засевает новых жителей окна,
    // а факт читается из DOM за один кадр.
    const wrap = document.createElement('div');
    wrap.className = 'md-table-wrap';
    const t = document.createElement('div');
    t.className = 'md-table';
    const cols = b.rows.reduce((m, r) => Math.max(m, r.length), 1);
    t.style.setProperty('--md-cols', String(cols));
    for (let r = 0; r < b.rows.length; r++) {
      for (let c = 0; c < cols; c++) {
        const cell = document.createElement('div');
        cell.className = 'md-td';
        if (b.head && r === 0) cell.dataset.head = '';
        inlineInto(cell, b.rows[r][c] || '', null);
        t.appendChild(cell);
      }
    }
    wrap.appendChild(t);
    return wrap;
  }
  if (b.type === 'code') {
    const pre = document.createElement('pre');
    pre.className = 'md-pre';
    if (b.open) pre.dataset.open = '';
    // Через markInto, а НЕ textContent: огородка была слепой зоной поиска.
    // Для агентной трассы это не угол — diff, лог, стектрейс и вывод тулов
    // живут именно здесь, и поиск по ним основной сценарий. Раньше find
    // попадание возвращал, navigate доезжал, а подсветки не было — ровно
    // то «нашлось, но не видно», против чего писался §22.
    const code = b.lines.join('\n');
    markInto(pre, code, linesMap(b.lines, b.offs));
    pre.__code = code;   // исходник для «копировать» — свойство, не атрибут DOM
    return pre;
  }
  if (b.type === 'h') {
    const h = document.createElement('div');
    h.className = 'md-h';
    h.dataset.level = String(b.level);
    inlineInto(h, b.lines[0], b.offs ? b.offs[0] : null);
    return h;
  }
  if (b.type === 'quote') {
    const q = document.createElement('div');
    q.className = 'md-quote';
    inlineInto(q, b.lines.join('\n'), linesMap(b.lines, b.offs));
    return q;
  }
  if (b.type === 'ul') {
    const ul = document.createElement('div');
    ul.className = 'md-ul';
    for (let k = 0; k < b.lines.length; k++) {
      const li = document.createElement('div');
      li.className = 'md-li';
      inlineInto(li, b.lines[k], b.offs ? b.offs[k] : null);
      ul.appendChild(li);
    }
    return ul;
  }
  const p = document.createElement('div');
  p.className = 'md-p';
  inlineInto(p, b.lines.join('\n'), linesMap(b.lines, b.offs));
  return p;
}

// ── Копирование блока кода ───────────────────────────────────────
// ОДНА пара кнопок на весь документ, а не на блок: при наведении она
// переезжает в <pre> под курсором (вверху справа и внизу справа) и уходит из
// него, когда курсор ушёл. Сколько бы ни было сообщений и блоков — два узла
// и три слушателя на document, без подписок на строку. Кнопки — absolute
// внутри <pre>: ни высоты, ни раскладки строки не меняют (кэш высот ленты
// цел), едут вместе с лентой без пересчёта позиций. Ушёл <pre> в пул или
// перерисовался стримом — кнопки уходят вместе с ним, а следующее
// наведение заберёт их снова. Чтение раскладки — одно, на наведение
// (высота блока: нижняя кнопка — только у блока выше max(300 px, пол-окна)). LOD 1/0 и тач — без
// кнопок: текста под полосами нет, наведения на таче нет.
const SVGNS = 'http://www.w3.org/2000/svg';
const CP = {top: null, bot: null, pre: null, timer: 0, done: false};
function cpIcon(paths, cls) {
  const svg = document.createElementNS(SVGNS, 'svg');
  svg.setAttribute('viewBox', '0 0 16 16');
  svg.setAttribute('aria-hidden', 'true');
  svg.setAttribute('class', cls);
  for (const d of paths) {
    const p = document.createElementNS(SVGNS, 'path');
    p.setAttribute('d', d);
    svg.appendChild(p);
  }
  return svg;
}
function cpButton(slot) {
  const b = document.createElement('button');
  b.type = 'button';
  b.className = 'md-copy';
  b.dataset.slot = slot;
  b.append(
    cpIcon(['M5.5 5.5h7v7h-7z', 'M3.5 10.5v-7h7'], 'md-copy__i md-copy__i--copy'),
    cpIcon(['M3.5 8.5l3 3 6-7'], 'md-copy__i md-copy__i--done'));
  b.addEventListener('pointerdown', (e) => { e.stopPropagation(); });
  b.addEventListener('click', cpClick);
  return b;
}
function cpTip() {
  const s = Texts.t(CP.done ? 'text.copied' : 'text.copyCode');
  for (const b of [CP.top, CP.bot]) {
    Tooltip.update(b, s);
    if (b.getAttribute('aria-label') !== s) b.setAttribute('aria-label', s);
  }
}
function cpInit() {
  if (CP.top || typeof document === 'undefined') return;
  CP.top = cpButton('top');
  CP.bot = cpButton('bot');
  Tooltip.attach(CP.top, Texts.t('text.copyCode'));
  Tooltip.attach(CP.bot, Texts.t('text.copyCode'));
  cpTip();
  Texts.onChange(cpTip);
  document.addEventListener('pointerover', cpOver, true);
  document.addEventListener('pointerout', (e) => { if (!e.relatedTarget) cpDetach(); }, true);
  // Нажатие мимо кнопок (выделение, перетаскивание строки) — кнопки прочь:
  // не мешают выделению и не попадают в копию перетаскивания.
  document.addEventListener('pointerdown', (e) => {
    if (CP.pre && e.target !== CP.top && e.target !== CP.bot &&
        !(e.target.closest && e.target.closest('.md-copy'))) cpDetach();
  }, true);
}
function cpDetach() {
  if (!CP.pre) return;
  CP.pre = null;
  if (CP.top.parentNode) CP.top.parentNode.removeChild(CP.top);
  if (CP.bot.parentNode) CP.bot.parentNode.removeChild(CP.bot);
}
function cpOver(e) {
  if (e.pointerType === 'touch') return;
  const t = e.target;
  if (t === CP.top || t === CP.bot) return;
  const pre = t.closest ? t.closest('.md-pre') : null;
  if (pre === CP.pre && (!pre || pre.isConnected)) return;
  cpDetach();
  if (!pre) return;
  const chunk = pre.closest('.ctrl-chunk-txt');
  if (!chunk || chunk.hasAttribute('data-bars')) return;
  const lodEl = chunk.closest('[data-lod]');
  if (lodEl && lodEl.dataset.lod !== '2') return;
  CP.pre = pre;
  pre.appendChild(CP.top);
  // Нижняя кнопка — только у высокого блока, у которого верх уезжает с
  // экрана: выше max(300 px, пол-окна). innerHeight раскладку не трогает;
  // offsetHeight — единственное чтение, раз на наведение.
  if (pre.offsetHeight > Math.max(CP_TWO_MIN, window.innerHeight * 0.5)) pre.appendChild(CP.bot);
}
const CP_TWO_MIN = 300;
async function cpClick(e) {
  e.preventDefault();
  e.stopPropagation();
  const pre = CP.pre;
  if (!pre) return;
  const code = pre.__code != null ? pre.__code : pre.textContent;
  let ok = false;
  try { await navigator.clipboard.writeText(code); ok = true; }
  catch (_) {
    // Запасной путь (нет разрешения / не secure context): один временный узел.
    const ta = document.createElement('textarea');
    ta.value = code;
    ta.style.cssText = 'position:fixed;left:-9999px;top:0;opacity:0';
    document.body.appendChild(ta);
    ta.select();
    try { ok = document.execCommand('copy'); } catch (_) { ok = false; }
    ta.remove();
  }
  if (!ok) return;
  CP.done = true;
  CP.top.dataset.done = ''; CP.bot.dataset.done = '';
  cpTip();
  clearTimeout(CP.timer);
  CP.timer = setTimeout(() => {
    CP.done = false;
    delete CP.top.dataset.done; delete CP.bot.dataset.done;
    cpTip();
  }, 1400);
}
cpInit();

// ── Просмотрщик ──────────────────────────────────────────────────
// ── Складки (folds) ───────────────────────────────────────
// Либа знает МЕХАНИКУ свёртки, а ПАТТЕРНЫ задаёт тот, кто её использует.
// В ядро не уезжает ничего: размышления разбирает GUI-модуль на стороне
// показа, а не флаги модели.
//
//   TextChunk.setFolds([
//     {open: '<thinking>', close: '</thinking>', title: 'Думаю'},
//     {open: {tag: 'Thought:', onlybegin: true},
//      close: {tag: 'Action:', onlybegin: true, keep: true}, title: 'Думаю'},
//     {open: '<spoiler title="*">', close: '</spoiler>', title: '*'},
//   ]);
//
// Маркер — строка или {tag, onlybegin, onlyend, keep}:
//   onlybegin — строка обязана НАЧИНАТЬСЯ с маркера;
//   onlyend   — КОНЧАТЬСЯ им; оба сразу = строка СОСТОИТ из маркера;
//   keep      — закрывающий маркер НЕ съедается. Нужен для ReAct-меток:
//               у `Thought:` своего закрытия нет вовсе, блок кончается там,
//               где НАЧИНАЕТСЯ следующая метка — и её надо оставить.
// Шаблон: ровно ОДИН `*`, нежадный; `*` в title подставляет захваченное.
// Порядок списка = приоритет. Внутри огородок складки НЕ ищутся — иначе diff
// со `<think>` внутри свернулся бы сам собой. Незакрытая складка мигает — это
// и есть «модель ещё думает», отдельного флага не нужно.
let FOLDS = [];
// Состояние подсветки (M4, §22). Оно НЕ в модели сообщений и НЕ правка DOM
// по факту поиска: строка уезжает в пул и возвращается ДРУГИМ экземпляром,
// так что разовая разметка исчезла бы при прокрутке. Применяется при
// отрисовке; seq канала растёт на каждую смену, чтобы чанк знал: пора заново.
//
// КАНАЛ ПОДСВЕТКИ — у каждой ленты свой ({q, seq}): поиск в одной ленте не
// красит другие. Чанк берёт канал из opts.hl; нет — общий GLOBAL_HL (его
// двигает TextChunk.setHighlight, для обратной совместимости). HL — запрос
// канала, который рисуется ПРЯМО СЕЙЧАС: отрисовка синхронная, поэтому
// модульная переменная безопасна и markInto не надо протаскивать канал.
let HL = null;
const GLOBAL_HL = {q: null, seq: 0};
function makeChannel() {
  return {q: null, seq: 0, set(opts) { this.q = (opts && opts.text) ? opts : null; this.seq++; Ticker.request(); }};
}
// Счётчик попаданий в отрисовываемом сейчас чанке и его ключ — чтобы пометить
// ровно то попадание, на котором стоит навигация.
let HLN = 0, HLCHUNK = null;
// Смонтированные текстовые чанки — по образцу spinner/scrollbar. Смена
// подсветки НЕ приходит через update(): его зовёт MessageRow при заполнении
// тела, а поиск тела не меняет. Без своей сверки получалось: включил поиск —
// в окне ничего, прокрутил — подсветились только новые строки, выключил —
// на старых осталась висеть.
const hlMounted = new Set();
Ticker.register('write', () => {
  for (const c of hlMounted) c._syncHl();
});
// Тот же перечень живых — для смены языка (заголовки складок).
Texts.onChange(() => { for (const c of Array.from(hlMounted)) c._relabel(); });

function normMarker(m) {
  if (m == null) return null;
  if (typeof m === 'string') return {tag: m, onlybegin: false, onlyend: false, keep: false};
  return {
    tag: String(m.tag == null ? '' : m.tag),
    onlybegin: !!m.onlybegin, onlyend: !!m.onlyend, keep: !!m.keep,
  };
}

// title: строка ('*' — подстановка захвата) или функция (cap) → строка.
// Функция — для заголовков на языке интерфейса: она зовётся при отрисовке
// и заново при смене языка (Texts), так что «Думаю» → «Thinking» без
// пересборки чанков. Пустой title без захвата — текст либы text.foldDefault.
export function setFolds(list) {
  FOLDS = (list || []).map((f) => ({
    open: normMarker(f.open),
    close: normMarker(f.close),
    title: typeof f.title === 'function' ? f.title
      : (f.title && typeof f.title === 'object') ? String(f.title.tag || '') : String(f.title || ''),
  })).filter((f) => f.open && f.open.tag);
  // Набор складок сменился — живые чанки перерисовываются: иначе до первого
  // ухода в пул они показывали бы складки по старым правилам.
  for (const c of Array.from(hlMounted)) c._refold();
}

function callTitle(fn, cap) {
  try { const v = fn(cap); return v == null ? '' : String(v); }
  catch (e) { console.error('[text] title складки упал:', e); return ''; }
}

// Заголовок складки + признак «живого» (пересчитывается при смене языка):
// функция хозяина или текст либы по умолчанию. Строка хозяина и захват —
// данные, их не трогаем.
function foldTitle(tf, cap) {
  if (typeof tf === 'function') return {title: callTitle(tf, cap), dyn: {fn: tf, cap}};
  if (tf.indexOf('*') >= 0) return {title: tf.split('*').join(cap), dyn: null};
  if (tf) return {title: tf, dyn: null};
  if (cap) return {title: cap, dyn: null};
  return {title: Texts.t('text.foldDefault'), dyn: {fn: null, cap: ''}};
}

// Маркер в строке: {i, end, cap} или null.
function matchMarker(line, mk) {
  if (!mk || !mk.tag) return null;
  const star = mk.tag.indexOf('*');
  if (star < 0) {
    const i = mk.onlybegin ? (line.startsWith(mk.tag) ? 0 : -1) : line.indexOf(mk.tag);
    if (i < 0) return null;
    const end = i + mk.tag.length;
    if (mk.onlyend && end !== line.length) return null;
    return {i, end, cap: ''};
  }
  const pre = mk.tag.slice(0, star), post = mk.tag.slice(star + 1);
  const i = mk.onlybegin ? (line.startsWith(pre) ? 0 : -1) : line.indexOf(pre);
  if (i < 0) return null;
  const from = i + pre.length;
  let end, cap;
  if (post) {
    const j = line.indexOf(post, from);        // нежадный захват
    if (j < 0) return null;
    cap = line.slice(from, j);
    end = j + post.length;
  } else {
    cap = line.slice(from);
    end = line.length;
  }
  if (mk.onlyend && end !== line.length) return null;
  return {i, end, cap};
}

const isFence = (ln) => /^\s*```/.test(ln);

// Текст → сегменты [{type:'plain',text,base} | {type:'fold',title,body,bodyBase,open}].
// base/bodyBase — смещение первой строки сегмента в ИСХОДНОМ тексте чанка:
// без них абсолютный адрес попадания внутри складки не восстановить.
function scanFolds(text) { return scanFoldsFull(text).segs; }

// Один сканер на отрисовку И на поиск: сегменты для _full, а заодно
// абсолютные пролёты тел складок (spans) и самих маркеров (marks) для
// findInText. Раньше у поиска был свой проход, и он расходился с отрисовкой
// на краях (остаток строки после закрытия, keep-метки) — номер складки
// у navigate мог указать не на ту.
//
// Закрытие ищется и В ТОЙ ЖЕ строке, что открытие: «<think>коротко</think>»
// или «<spoiler>…</spoiler>» одной строкой — обычное дело. Раньше поиск
// закрытия начинался со следующей строки, и однострочная складка съедала
// весь остаток сообщения. Исключение — закрытие с onlybegin: «начало
// строки» в хвосте той же строки не наступает.
// Остаток строки после закрытия разбирается заново: там может начаться
// следующая складка. Прогресс гарантирован — каждый круг съедает хотя бы
// открывающий маркер.
function scanFoldsFull(text) {
  const src = String(text == null ? '' : text);
  if (FOLDS.length === 0) return {segs: [{type: 'plain', text: src, base: 0}], spans: [], marks: []};
  const lines = src.split('\n');
  // Абсолютное начало каждой строки; меняется, когда строка урезается
  // хвостом после закрывающего маркера.
  const lo = new Array(lines.length);
  for (let k = 0, p = 0; k < lines.length; k++) { lo[k] = p; p += lines[k].length + 1; }
  const out = [], spans = [], marks = [];
  let nf = 0;
  let buf = [], bufBase = 0;
  let inFence = false;
  const flush = () => {
    if (buf.length) { out.push({type: 'plain', text: buf.join('\n'), base: bufBase}); buf = []; }
  };
  const push = (s, off) => { if (buf.length === 0) bufBase = off; buf.push(s); };
  for (let i = 0; i < lines.length; i++) {
    const ln = lines[i];
    if (isFence(ln)) { inFence = !inFence; push(ln, lo[i]); continue; }
    if (inFence) { push(ln, lo[i]); continue; }
    let hit = null;
    for (const f of FOLDS) {
      const m = matchMarker(ln, f.open);
      if (m) { hit = {f, m}; break; }
    }
    if (!hit) { push(ln, lo[i]); continue; }
    const head = ln.slice(0, hit.m.i);
    if (head) push(head, lo[i]);
    flush();
    const close = hit.f.close;
    const keep = !!(close && close.keep);
    marks.push({from: lo[i] + hit.m.i, to: lo[i] + hit.m.end});
    const body = [];
    const tailBase = lo[i] + hit.m.end;
    let bodyBase = tailBase;
    const tail = ln.slice(hit.m.end);
    let closed = false, end = src.length;
    const c0 = (close && !close.onlybegin) ? matchMarker(tail, close) : null;
    if (c0) {
      // Закрытие в той же строке.
      const inner = tail.slice(0, c0.i);
      if (inner) body.push(inner);
      closed = true;
      end = tailBase + c0.i;
      if (!keep) marks.push({from: tailBase + c0.i, to: tailBase + c0.end});
      const restOff = keep ? c0.i : c0.end;
      const rest = tail.slice(restOff);
      if (rest) { lines[i] = rest; lo[i] = tailBase + restOff; i--; }
    } else {
      if (tail) body.push(tail);
      else bodyBase = lo[i] + ln.length + 1;   // тело начнётся со следующей строки
      let j = i + 1, fence2 = false;
      for (; j < lines.length; j++) {
        const l2 = lines[j];
        if (isFence(l2)) { fence2 = !fence2; body.push(l2); continue; }
        if (!fence2) {
          const c = matchMarker(l2, close);
          if (c) {
            const before = l2.slice(0, c.i);
            if (before) body.push(before);
            closed = true;
            end = lo[j] + c.i;
            if (keep) { i = j - 1; }
            else {
              marks.push({from: lo[j] + c.i, to: lo[j] + c.end});
              const after = l2.slice(c.end);
              if (after) { lines[j] = after; lo[j] = lo[j] + c.end; i = j - 1; } else i = j;
            }
            break;
          }
        }
        body.push(l2);
      }
      if (!closed) i = lines.length;
    }
    const ft = foldTitle(hit.f.title, hit.m.cap);
    out.push({
      type: 'fold',
      title: ft.title,
      dyn: ft.dyn,
      body: body.join('\n'),
      bodyBase,
      open: !closed,
    });
    spans.push({key: nf++, from: tailBase, to: end});
  }
  flush();
  return {segs: out, spans, marks};
}

// Состояние разворота — UI-состояние, не модель: общий банк по ключу чанка
// (l1/state_bank.js, §16), а не своя карта: тогда ракурс 3D-просмотрщика,
// зум картинки и разворот складки живут в одном месте с общим капом
// и вытеснением. Свёрнуто по умолчанию — значит запись появляется только
// у тронутых складок.
// Уникальный ключ на случай, когда у чанка нет id. Общий фоллбэк
// недопустим: тогда одна запись управляет складкой с тем же номером
// в ЛЮБОМ сообщении — развернул размышление здесь, открылся спойлер там.
let instSeq = 0;

function setExpanded(box, on) {
  box.toggleAttribute('data-expanded', on);
  box.querySelector('.md-fold__sum').setAttribute('aria-expanded', String(on));
  if (on) ChunkState.set(box.dataset.foldKey, 'fold', true);
  else ChunkState.clear(box.dataset.foldKey, 'fold');
}

function renderFold(seg, key, dyn) {
  const box = document.createElement('div');
  box.className = 'md-fold';
  box.dataset.foldKey = key;
  if (seg.open) box.dataset.openEnded = '';
  const expanded = ChunkState.get(key, 'fold') === true;
  if (expanded) box.dataset.expanded = '';
  const sum = document.createElement('div');
  sum.className = 'md-fold__sum';
  sum.setAttribute('role', 'button');
  sum.setAttribute('aria-expanded', expanded ? 'true' : 'false');
  sum.tabIndex = 0;
  const chev = document.createElement('span');
  chev.className = 'md-fold__chev';
  chev.textContent = '▸';
  const lab = document.createElement('span');
  lab.className = 'md-fold__title';
  lab.textContent = seg.title;
  if (seg.dyn && dyn) dyn.push({lab, fn: seg.dyn.fn, cap: seg.dyn.cap});
  sum.append(chev, lab);
  const body = document.createElement('div');
  body.className = 'md-fold__body';
  for (const b of splitBlocks(seg.body, seg.bodyBase)) body.appendChild(renderBlock(b));
  box.append(sum, body);
  return box;
}

function factory() {
  const node = document.createElement('div');
  node.className = 'ctrl-chunk-txt';
  // Для raw-режима держим ОДИН Text-узел: дописывание идёт через appendData,
  // а не переустановкой textContent (та рушит узел и создаёт заново).
  let rawText = null;
  let mode = 'raw';
  let text = '';
  let onLink = null;
  let hlSeq = -1, hlChan = null, chan = GLOBAL_HL;
  let chunkKey = 'c', foldKey = 'c';
  const instKey = 'inst' + (++instSeq);
  // Заголовки складок, которые переписываются при смене языка.
  let dynTitles = [];
  // Незакрытая складка в хвосте (из _full) — для дописа стрима: {box, body, n}.
  let tailFold = null;

  const hit = (e) => {
    const a = e.target.closest && e.target.closest('.md-link');
    if (!a || !a.dataset.href) return null;
    return a.dataset.href;
  };
  const fire = (href) => {
    // Контракт перехвата: onLink возвращает true — клик обработан,
    // каноническое открытие НЕ выполняется. Любое другое значение —
    // проваливаемся в дефолт. Так фронтенд сможет, например, увидеть путь
    // в @@working_dir@@ и открыть файл вкладкой, а всё остальное отдать либе.
    if (onLink && onLink(href, isExternalHref(href)) === true) return;
    openHref(href);
  };
  const onClick = (e) => {
    // Свёртка: клик по шапке переключает и запоминает в банке.
    const sum = e.target.closest && e.target.closest('.md-fold__sum');
    if (sum) {
      sum.dispatchEvent(new Event('feed-fold-toggle', {bubbles: true}));
      const box = sum.parentNode;
      e.preventDefault();
      const on = !(box.dataset.expanded !== undefined);
      setExpanded(box, on);
      return;
    }
    const href = hit(e);
    if (!href) return;
    e.preventDefault();
    fire(href);
  };
  const onKey = (e) => {
    if (e.key !== 'Enter' && e.key !== ' ') return;
    const sum = e.target.closest && e.target.closest('.md-fold__sum');
    if (sum) { e.preventDefault(); sum.click(); return; }
    const href = hit(e);
    if (!href) return;
    e.preventDefault();
    fire(href);
  };

  const ctrl = {
    node, kind: 'text',

    revealFold(key) {
      const box = node.querySelector('[data-fold-key="' + CSS.escape(key) + '"]');
      if (box) setExpanded(box, true);
    },

    readingPoint(y, target) {
      if (target) return {fold: target.closest('[data-fold-key]')?.dataset.foldKey};
      const bounds = node.getBoundingClientRect();
      const x = bounds.left + Math.min(bounds.width / 2, 8 * bounds.width / (node.offsetWidth || 1));
      const caret = document.caretPositionFromPoint?.(x, y);
      const range = caret ? null : document.caretRangeFromPoint?.(x, y);
      let leaf = caret?.offsetNode ?? range?.startContainer;
      if (leaf?.nodeType !== Node.TEXT_NODE || !leaf.length || !node.contains(leaf)) return null;
      const offset = Math.min(caret?.offset ?? range.startOffset, leaf.length - 1);
      const prefix = leaf.data.slice(Math.max(0, offset - 12), offset + 1);
      const path = [];
      while (leaf !== node) {
        const parent = leaf.parentNode;
        path.push(Array.prototype.indexOf.call(parent.childNodes, leaf));
        leaf = parent;
      }
      return {path, offset, prefix};
    },

    readingTop(point) {
      let rect;
      if (point.fold != null) {
        rect = node.querySelector('[data-fold-key="' + CSS.escape(point.fold) + '"] .md-fold__sum')?.getBoundingClientRect();
      } else if (point.path) {
        let leaf = node;
        for (let i = point.path.length - 1; leaf && i >= 0; i--) leaf = leaf.childNodes[point.path[i]];
        if (leaf?.nodeType !== Node.TEXT_NODE || leaf.data.slice(Math.max(0, point.offset - 12),
            point.offset + 1) !== point.prefix) return null;
        const range = document.createRange();
        range.setStart(leaf, point.offset);
        range.setEnd(leaf, point.offset + 1);
        rect = range.getBoundingClientRect();
      }
      return rect?.height ? rect.top : null;
    },

    mount(host, opts) {
      host.appendChild(node);
      hlMounted.add(this);
      node.addEventListener('click', onClick);
      node.addEventListener('keydown', onKey);
      this.update(opts);
    },

    update(opts) {
      const o = opts || {};
      const ch = o.chunk || {};
      // markdown — ИНВАРИАНТ: текстовый чанк рисуется с разметкой, если не сказано
      // обратное. Сырой режим (raw) — исключение для того, что обязано быть
      // буквальным и не может быть огорожено на бекенде (дампы, бинарь
      // в текстовом виде).
      const nextMode = ch.raw ? 'raw' : 'md';
      const nextText = ch.text || '';
      chunkKey = ch.id != null ? String(ch.id) : instKey;
      foldKey = o.stateKey || chunkKey;
      if (ch.mono) node.dataset.mono = ''; else delete node.dataset.mono;
      onLink = o.onLink || null;
      chan = o.hl || GLOBAL_HL;
      if (nextMode !== mode) { mode = nextMode; text = ''; node.textContent = ''; rawText = null; }
      // Подсветка сменилась — перерисоваться обязательно, даже если текст
      // тот же: именно так подсветка переживает уезд строки в пул.
      if (hlChan !== chan || hlSeq !== chan.seq) { this._full(nextText); return; }
      if (nextText === text) return;
      // Стрим-путь ОПЦИОНАЛЕН: opts.stream === false → всегда полная
      // перерисовка. Полная всегда корректна, просто дороже; префикс-диф
      // полезен только пока текст растёт монотонно (гарантия М-5 канона).
      if (o.stream !== false && text && nextText.startsWith(text)) {
        this.appendText(nextText.slice(text.length));
      } else this._full(nextText);
    },

    _full(t) {
      text = t;
      node.textContent = '';
      rawText = null;
      dynTitles = [];
      tailFold = null;
      hlSeq = chan.seq; hlChan = chan;
      HL = chan.q;
      HLN = 0;
      HLCHUNK = chunkKey;
      if (mode === 'raw') {
        // Сырой текст тоже подсвечивается: diff и лог — первое, что ищут.
        // Но когда подсветки нет, держим РОВНО один Text-узел — от него
        // зависит дешёвый стрим-путь через appendData.
        if (HL && HL.text) markInto(node, t, 0);
        else { rawText = document.createTextNode(t); node.appendChild(rawText); }
      } else {
        // Складки ищутся ДО блоков: внутри складки разметка работает так же.
        const segs = scanFolds(t);
        let nf = 0;
        for (const s of segs) {
          if (s.type === 'fold') node.appendChild(renderFold(s, foldKey + '#' + (nf++), dynTitles));
          else for (const b of splitBlocks(s.text, s.base)) node.appendChild(renderBlock(b));
        }
        // Хвост — незакрытая складка: стрим дописывает в неё (appendText).
        const last = segs[segs.length - 1];
        tailFold = (last && last.type === 'fold' && last.open && node.lastChild)
          ? {box: node.lastChild, body: node.lastChild.lastChild, n: segs.length} : null;
      }
    },

    // Дописать хвост. raw — appendData на существующем Text-узле.
    // md — перерисовать ТОЛЬКО последний блок: предыдущие стабильны, пока
    // хвост не закрыл блок; если закрыл — последний блок и перерисуется.
    appendText(tail) {
      if (!tail) return;
      text += tail;
      HL = chan.q;
      if (mode === 'raw') {
        // С активной подсветкой дешёвый допис невозможен: хвост мог породить
        // новое вхождение или дополнить прежнее до целого слова.
        if (HL && HL.text) { this._full(text); return; }
        if (rawText) rawText.appendData(tail);
        else { rawText = document.createTextNode(text); node.appendChild(rawText); }
        return;
      }
      // Со складками общий хвостовой путь не годится: пришедшее закрытие
      // меняет СТРУКТУРУ выше, а не только последний блок.
      if (FOLDS.length) {
        // Хвост внутри незакрытой складки (модель думает): шапка и рамка —
        // те же узлы, дописывается только тело, его последний блок. Иначе на
        // каждый токен шапка пересоздавалась, и щелчок по ней терялся (click
        // требует, чтобы pointerdown и pointerup пришли в один узел).
        // Добавленный хвост может повлиять только на последний сегмент:
        // раньше складка была открыта до конца текста. Число сегментов то же
        // и последний — складка ⇒ сменилось только её тело (и, может, она
        // закрылась). Подсветка поиска нумерует вхождения по всему чанку —
        // с ней по-старому, целиком.
        const tf = tailFold;
        if (tf && !(HL && HL.text) && tf.box.isConnected) {
          const segs = scanFolds(text);
          const last = segs[segs.length - 1];
          if (segs.length === tf.n && last.type === 'fold') {
            const fb = splitBlocks(last.body, last.bodyBase);
            const body = tf.body, keep = fb.length - 1;
            while (body.childNodes.length > keep) body.removeChild(body.lastChild);
            for (let i = body.childNodes.length; i < fb.length; i++) body.appendChild(renderBlock(fb[i]));
            if (!last.open) { delete tf.box.dataset.openEnded; tailFold = null; }
            return;
          }
        }
        this._full(text);
        return;
      }
      const blocks = splitBlocks(text, 0);
      const keep = blocks.length - 1;
      while (node.childNodes.length > keep) node.removeChild(node.lastChild);
      for (let i = node.childNodes.length; i < blocks.length; i++) {
        node.appendChild(renderBlock(blocks[i]));
      }
    },

    // Сверка поколения подсветки в своей фазе: так и включение, и выключение
    // применяются к текущему окну без прокрутки.
    _syncHl() {
      if ((hlChan === chan && hlSeq === chan.seq) || !text) return;
      this._full(text);
    },

    get text() { return text; },

    // Смена языка: только «живые» заголовки складок. Подтверждение ссылки
    // берётся в момент щелчка, остальной текст — данные.
    _relabel() {
      for (const d of dynTitles) {
        const s = d.fn ? callTitle(d.fn, d.cap) : Texts.t('text.foldDefault');
        if (d.lab.textContent !== s) d.lab.textContent = s;
      }
    },
    // Сменился набор складок (setFolds) — перерисовать по новым правилам.
    _refold() { if (mode === 'md' && text) this._full(text); },

    unmount() {
      hlMounted.delete(this);
      // Снимаем ЗДЕСЬ, а не в reset: навешивает mount, значит снимать обязан
      // его пара. С откатом в reset цикл mount → unmount → mount копил слушатели
      // на одном узле — тихая утечка, видная только по деградации через час.
      node.removeEventListener('click', onClick);
      node.removeEventListener('keydown', onKey);
      if (node.parentNode) node.parentNode.removeChild(node);
    },

    reset() {
      this.unmount();
      node.textContent = '';
      for (const k of Object.keys(node.dataset)) delete node.dataset[k];
      rawText = null; text = ''; mode = 'raw'; onLink = null; dynTitles = []; tailFold = null;
    },
  };
  return ctrl;
}

Pool.define('chunk-txt', factory);

// ── Поиск: текст чанка без DOM (M4, §22) ─────────────────────────
// Искать обязано ПО МОДЕЛИ: в DOM десятки строк из десятков тысяч.
// Смещения — по ИСХОДНОМУ тексту чанка: тот же принцип, что у координат
// композера (разметка в координаты не входит), поэтому raw и md
// адресуются одинаково и клиенту не надо знать режим чанка.
//
// Границы складок отдаются ВМЕСТЕ с попаданием: без них navigate не узнает,
// надо ли разворачивать складку, и получится «нашлось, но не видно».
// Ключ складки считается тем же порядком, что в _full — иначе разворот
// пришёлся бы не на ту складку.
function foldSpans(text) {
  const r = scanFoldsFull(text);
  return {spans: r.spans, marks: r.marks};
}

// Все вхождения в тексте чанка. Опции те же, что у Feed.find.
export function findInText(text, opts) {
  const o = opts || {};
  const needle = String(o.text == null ? '' : o.text);
  if (!needle) return [];
  const src = String(text == null ? '' : text);
  const hay = o.caseSensitive ? src : src.toLowerCase();
  const pat = o.caseSensitive ? needle : needle.toLowerCase();
  const fs = foldSpans(src);
  const folds = fs.spans, marks = fs.marks;
  const inFolds = o.inFolds === undefined ? true : !!o.inFolds;
  const isWord = (ch) => /[\p{L}\p{N}_]/u.test(ch);
  const out = [];
  let from = 0;
  for (;;) {
    const at = hay.indexOf(pat, from);
    if (at < 0) break;
    from = at + 1;
    if (o.wholeWord) {
      const before = at > 0 ? src[at - 1] : ' ';
      const after = at + pat.length < src.length ? src[at + pat.length] : ' ';
      if (isWord(before) || isWord(after)) continue;
    }
    // Внутри маркера складки — не попадание: этого текста на экране нет.
    let inMark = false;
    for (const m of marks) {
      if (at >= m.from && at < m.to) { inMark = true; break; }
    }
    if (inMark) continue;
    let fold = null;
    for (const f of folds) {
      if (at >= f.from && at < f.to) { fold = f.key; break; }
    }
    if (fold != null && !inFolds) continue;
    out.push({start: at, length: needle.length, fold});
  }
  return out;
}

const estimates = new WeakMap();

export const TextChunk = {
  type: 'text',
  estimateHeight(chunk, width, lod, tailLines, lineHeight = 20, charWidth = 8, stateKey = chunk.id) {
    const columns = Math.max(1, Math.floor(width / charWidth));
    const text = chunk.text || '';
    let entry = estimates.get(chunk);
    if (!entry || entry.text !== text || entry.folds !== FOLDS || entry.raw !== chunk.raw) {
      const segments = chunk.raw ? [{type: 'plain', text}] : scanFolds(text);
      entry = {text, folds: FOLDS, raw: chunk.raw, segments: segments.map(s => ({
        fold: s.type === 'fold', pending: s.open, lines: (s.body ?? s.text).split('\n').map(l => l.length),
      }))};
      estimates.set(chunk, entry);
    }
    let count = 0, fold = 0;
    for (const s of entry.segments) {
      let limit = Infinity;
      if (s.fold) {
        count++;
        if (!ChunkState.get(stateKey + '#' + fold++, 'fold')) limit = s.pending ? tailLines || 0 : 0;
      }
      let visible = 0;
      if (limit) for (const length of s.lines) {
        visible += Math.max(1, Math.ceil(length / columns));
        if (visible >= limit) break;
      }
      count += Math.min(limit, visible);
    }
    return Math.max(1, count) * lineHeight;
  },
  setFolds,
  findInText,
  // Подсветка — СОСТОЯНИЕ ПОИСКА, применяемое при отрисовке, а не разовая
  // правка DOM: строка уезжает в пул и возвращается ДРУГИМ экземпляром.
  // Общий канал (все чанки без своего). Лента пользуется своим — см. Feed.
  setHighlight(opts) { GLOBAL_HL.q = (opts && opts.text) ? opts : null; GLOBAL_HL.seq++; Ticker.request(); },
  // Новый независимый канал: {set(opts)}; передаётся чанкам опцией hl.
  highlightChannel() { return makeChannel(); },
  lease() { return Pool.lease('chunk-txt'); },
  release(c) { Pool.release('chunk-txt', c); },
};
