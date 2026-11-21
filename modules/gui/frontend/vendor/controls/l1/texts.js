// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Texts — тексты либы, которые видит человек (Л-6).
//
// Один словарь на либу: все языки рядом, ключ — с приставкой контрола
// (`message.edit`, `composer.bold`…). Порядок поиска текста:
//
//   1. источник хозяина  setTextSource((key, params, lang) → string | undefined)
//      строка берётся КАК ЕСТЬ — подстановку параметров хозяин делает сам;
//   2. словарь языка — сначала точный код ('ru-RU'), потом базовый ('ru');
//   3. английский;
//   4. сам ключ — пропуск сразу видно на экране (и одно предупреждение в консоль).
//
// Шаблон: `{имя}` заменяется параметром. Число форматируется по языку
// (Intl.NumberFormat: «1 000» / «1,000»), строка вставляется как есть — так
// имена файлов и id не получают разделителей разрядов. Плейсхолдер без
// параметра остаётся буквально. Результат идёт только в textContent / title /
// aria-label / confirm, поэтому не экранируется.
//
// Множественное число: запись словаря — объект категорий Intl.PluralRules
// ({zero, one, two, few, many, other}); ветка выбирается по params.n правилами
// ЯЗЫКА СЛОВАРЯ, из которого взята запись. `other` обязателен.
//
// Не переводится: исключения, console, подписи нарушений инвариантов — это
// тексты для разработчика, а не для человека.
//
// Смена языка или источника — ОДНА синхронная рассылка onChange. Контролы
// либы подписаны на уровне модуля (liveSet) и переписывают у живых экземпляров
// ТОЛЬКО свои тексты — не update(): тот у строки ленты пересобирает слоты
// чанков и убил бы живые песочницы.
import { valueKey } from './value.js';

const DICT = {
  en: {
    'message.edit':          'Edit',
    'message.reply':         'Reply',
    'message.forward':       'Forward',
    'message.delete':        'Delete',
    'message.deleteConfirm': 'Delete?',
    'message.deleteYes':     'Yes',
    'message.deleteNo':      'No',
    'message.forwardedFrom': 'Forwarded from {name}',
    'message.waiting':       'awaiting reply',
    'editor.commit':         'ok',
    'editor.cancel':         'cancel',
    'svc.count':             {one: '{n} service message', other: '{n} service messages'},
    'svc.hide':              'hide service messages',
    'text.foldDefault':      'Hidden',
    'text.copyCode':         'Copy to clipboard',
    'text.copied':           'Copied',
    'text.externalLink':     'This link leads to an external resource that may be unsafe.\n\n{href}\n\nOpen it?',
    'chunk.download':        'Download',
    'chunk.downloadFile':    'Download {name}',
    'chunk.empty':           'empty chunk',
    'chunk.openHint':        'Double-click to open',
    'composer.cut': 'Cut',
    'composer.copy': 'Copy',
    'composer.paste': 'Paste',
    'composer.clipboardUnavailable': 'Clipboard unavailable. Use the keyboard shortcut.',
    'composer.bold':         'Bold',
    'composer.italic':       'Italic',
    'composer.mono':         'Monospace',
    'composer.list':         'List',
    'composer.codeblock':    'Code block',
    'composer.undo':         'Undo',
    'composer.redo':         'Redo',
    'editor.heading':        'Heading',
    'editor.quote':          'Quote',
    'editor.link':           'Link',
    'editor.table':          'Table',
    'editor.strike':         'Strikethrough',
    'editor.modeCode':       'Show markdown',
    'editor.modeRich':       'Show formatted',
    'color.available':       'Available colors',
    'color.standard':        'Standard colors',
    'color.transparent':     'Transparent',
    'color.hex':             'Color, HEX',
    'color.sv':              'Saturation and brightness',
    'color.hue':             'Hue',
    'color.alpha':           'Opacity',
    'color.old':             'Was — click to restore',
    'color.new':             'New',
    'color.pick':            'Choose color',
    'color.tabPalette':      'Palette',
    'color.tabField':        'Spectrum',
    'composer.atom':         'chunk',
    'composer.fileName':     'file-{n}',
    'composer.pasteName':    'paste-{n}.png',
    'iframe.app':            'app',
    'iframe.warm':           'background',
    'iframe.sleeping':       'asleep — click to wake',
    'iframe.clickToLoad':    '↓ {size} — click to load',
    'iframe.clickToLoadUnknown': 'Load preview — size unknown',
    'iframe.frozen':         'snapshot',
    'iframe.frozenValue':    'snapshot: {value}',
    'iframe.err.no-backend': 'the viewer has no backend',
    'iframe.err.frozen':     'the viewer is a snapshot and is not live',
    'iframe.err.busy':       'too many calls at once',
    'iframe.err.timeout':    'timeout',
    'iframe.err.failed':     'call failed',
    'unit.byte':             'B',
    'unit.kilobyte':         'KB',
    'unit.megabyte':         'MB',
    'unit.gigabyte':         'GB',
    'unit.terabyte':         'TB',
  },
  ru: {
    'message.edit':          'Править',
    'message.reply':         'Ответить',
    'message.forward':       'Переслать',
    'message.delete':        'Удалить',
    'message.deleteConfirm': 'Удалить?',
    'message.deleteYes':     'Да',
    'message.deleteNo':      'Нет',
    'message.forwardedFrom': 'Переслано от {name}',
    'message.waiting':       'ждёт ответа',
    'editor.commit':         'ок',
    'editor.cancel':         'отмена',
    'svc.count':             {one: '{n} служебное', few: '{n} служебных', many: '{n} служебных', other: '{n} служебного'},
    'svc.hide':              'скрыть служебные',
    'text.foldDefault':      'Скрытое',
    'text.copyCode':         'Копировать в буфер обмена',
    'text.copied':           'Скопировано',
    'text.externalLink':     'Ссылка ведёт на внешний ресурс, который может быть небезопасен.\n\n{href}\n\nОткрыть?',
    'chunk.download':        'Скачать',
    'chunk.downloadFile':    'Скачать {name}',
    'chunk.empty':           'пустой чанк',
    'chunk.openHint':        'Двойной щелчок — открыть',
    'composer.cut': 'Вырезать',
    'composer.copy': 'Копировать',
    'composer.paste': 'Вставить',
    'composer.clipboardUnavailable': 'Буфер обмена недоступен. Воспользуйтесь сочетанием клавиш.',
    'composer.bold':         'Полужирный',
    'composer.italic':       'Курсив',
    'composer.mono':         'Моноширинный',
    'composer.list':         'Список',
    'composer.codeblock':    'Блок кода',
    'composer.undo':         'Отменить',
    'composer.redo':         'Повторить',
    'editor.heading':        'Заголовок',
    'editor.quote':          'Цитата',
    'editor.link':           'Ссылка',
    'editor.table':          'Таблица',
    'editor.strike':         'Зачёркнутый',
    'editor.modeCode':       'Показать разметку',
    'editor.modeRich':       'Показать оформление',
    'color.available':       'Доступные цвета',
    'color.standard':        'Основные цвета',
    'color.transparent':     'Прозрачный',
    'color.hex':             'Цвет, HEX',
    'color.sv':              'Насыщенность и яркость',
    'color.hue':             'Тон',
    'color.alpha':           'Непрозрачность',
    'color.old':             'Было — щёлкните, чтобы вернуть',
    'color.new':             'Стало',
    'color.pick':            'Выбрать цвет',
    'color.tabPalette':      'Палитра',
    'color.tabField':        'Спектр',
    'composer.atom':         'чанк',
    'composer.fileName':     'файл-{n}',
    'composer.pasteName':    'вставка-{n}.png',
    'iframe.app':            'приложение',
    'iframe.warm':           'фон',
    'iframe.sleeping':       'спит — клик, чтобы оживить',
    'iframe.clickToLoad':    '↓ {size} — клик, чтобы загрузить',
    'iframe.clickToLoadUnknown': 'Загрузить просмотр — размер неизвестен',
    'iframe.frozen':         'слепок',
    'iframe.frozenValue':    'слепок: {value}',
    'iframe.err.no-backend': 'у просмотрщика нет бекенда',
    'iframe.err.frozen':     'просмотрщик — слепок, он не живой',
    'iframe.err.busy':       'слишком много вызовов сразу',
    'iframe.err.timeout':    'таймаут',
    'iframe.err.failed':     'вызов не удался',
    'unit.byte':             'Б',
    'unit.kilobyte':         'КБ',
    'unit.megabyte':         'МБ',
    'unit.gigabyte':         'ГБ',
    'unit.terabyte':         'ТБ',
  },
};

// Язык при старте — русский (В-1): до первого setLanguage ничего не меняется.
let lang = 'ru';
let chain = null;          // [{code, dict}] для текущего языка, лениво
let source = null;
const subs = new Set();
const warned = new Set();
const pluralCache = new Map();
const numCache = new Map();

function canon(code) {
  if (typeof code !== 'string' || !code.trim()) throw new TypeError('[texts] код языка — непустая строка');
  try { return Intl.getCanonicalLocales(code.trim())[0]; }
  catch (_) { throw new RangeError('[texts] неверный код языка: ' + code); }
}

function chainFor(code) {
  const out = [];
  const add = (c) => { if (DICT[c] && !out.some(x => x.code === c)) out.push({code: c, dict: DICT[c]}); };
  add(code);
  add(code.split('-')[0].toLowerCase());
  add('en');
  return out;
}

function warnOnce(tag, msg) {
  if (warned.has(tag)) return;
  warned.add(tag);
  console.warn(msg);
}

function plural(code, n) {
  let pr = pluralCache.get(code);
  if (!pr) { pr = new Intl.PluralRules(code); pluralCache.set(code, pr); }
  return pr.select(n);
}

function numFmt(opts) {
  const key = lang + '|' + (opts ? valueKey(opts) : '');
  let f = numCache.get(key);
  if (!f) { f = new Intl.NumberFormat(lang, opts || undefined); numCache.set(key, f); }
  return f;
}

function fmtNumber(n, opts) { return numFmt(opts).format(n); }

function format(template, params) {
  const s = String(template == null ? '' : template);
  if (!params || s.indexOf('{') < 0) return s;
  return s.replace(/\{([A-Za-z_][\w]*)\}/g, (m, name) => {
    if (!Object.prototype.hasOwnProperty.call(params, name)) return m;
    const v = params[name];
    if (typeof v === 'number') return Number.isFinite(v) ? fmtNumber(v) : String(v);
    return v == null ? '' : String(v);
  });
}

function fromDict(key, params) {
  if (!chain) chain = chainFor(lang);
  for (const {code, dict} of chain) {
    if (!Object.prototype.hasOwnProperty.call(dict, key)) continue;
    let e = dict[key];
    if (e && typeof e === 'object') {
      const n = params && typeof params.n === 'number' ? params.n : NaN;
      e = (Number.isFinite(n) && e[plural(code, n)]) || e.other;
    }
    return format(e, params);
  }
  return null;
}

function t(key, params) {
  if (source) {
    let v;
    try { v = source(key, params || {}, lang); }
    catch (e) { warnOnce('src-throw:' + key, '[texts] источник хозяина упал на ключе ' + key + ': ' + (e && e.message || e)); }
    if (typeof v === 'string') return v;
    if (v != null) warnOnce('src-type:' + key, '[texts] источник хозяина вернул не строку для ключа ' + key + ' — взят текст либы');
  }
  const s = fromDict(key, params);
  if (s != null) return s;
  warnOnce('miss:' + key, '[texts] нет текста для ключа ' + key);
  return key;
}

const UNITS = ['byte', 'kilobyte', 'megabyte', 'gigabyte', 'terabyte'];
function fmtBytes(bytes) {
  let v = Math.max(0, +bytes || 0), i = 0;
  while (v >= 1024 && i < UNITS.length - 1) { v /= 1024; i++; }
  const digits = i === 0 ? 0 : (v < 10 ? 1 : 0);
  try {
    return numFmt({style: 'unit', unit: UNITS[i], unitDisplay: 'short', maximumFractionDigits: digits}).format(v);
  } catch (_) {
    // Движок без единиц в Intl: число по языку + единица из словаря.
    return fmtNumber(v, {maximumFractionDigits: digits}) + ' ' + t('unit.' + UNITS[i]);
  }
}

function emit(ev) {
  for (const fn of Array.from(subs)) {
    try { fn(ev); } catch (e) { console.error('[texts] подписчик onChange упал:', e); }
  }
}

export const Texts = {
  t,
  format,
  fmtNumber,
  fmtBytes,
  lang() { return lang; },

  // Смена языка. Тот же код — ничего не происходит, возвращает false.
  // Неизвестный словарю язык разрешён: тексты дадут источник хозяина или
  // английский, а числа и размеры отформатируются по этому коду.
  setLanguage(code) {
    const c = canon(code);
    if (c === lang) return false;
    const prev = lang;
    lang = c;
    chain = null;
    emit({reason: 'lang', lang, prev});
    return true;
  },

  // Источник хозяина: (key, params, lang) → string | undefined. null — снять.
  // Вызов ВСЕГДА рассылает onChange, даже с той же функцией: так хозяин
  // сообщает «мои тексты поменялись» (или Texts.refresh()).
  setTextSource(fn) {
    if (fn != null && typeof fn !== 'function') throw new TypeError('[texts] источник — функция или null');
    source = fn || null;
    emit({reason: 'source', lang, prev: lang});
  },
  refresh() { emit({reason: 'refresh', lang, prev: lang}); },

  // Подписка на смену: fn({reason: 'lang'|'source'|'refresh', lang, prev}) → off.
  onChange(fn) {
    if (typeof fn !== 'function') throw new TypeError('[texts] onChange ждёт функцию');
    subs.add(fn);
    return () => subs.delete(fn);
  },

  // Для хозяина и тестов: полный перечень ключей и словарь языка (копия).
  keys() { return Object.keys(DICT.en).sort(); },
  languages() { return Object.keys(DICT); },
  dictionary(code) { const d = DICT[code]; return d ? structuredClone(d) : null; },
};

// Перечень живых экземпляров модуля контролов: одна подписка на модуль,
// у каждого экземпляра — метод _relabel(ev). Экземпляр сам добавляет себя
// в mount и убирает в unmount. Рассылка идёт по копии: перерисовка вправе
// снять кого-то с монтирования.
export function liveSet() {
  const set = new Set();
  Texts.onChange((ev) => {
    for (const c of Array.from(set)) {
      try { c._relabel(ev); } catch (e) { console.error('[texts] перерисовка текстов упала:', e); }
    }
  });
  return set;
}

// Явная подпись хозяина главнее словаря. Строка — шаблон с теми же
// плейсхолдерами, что у ключа; функция — (params) → string. need — имя
// параметра, без которого шаблон теряет смысл (имя автора, счётчик):
// его отсутствие в строке — ошибка хозяина, о ней предупреждаем один раз.
export function labelOf(explicit, key, params, need) {
  if (typeof explicit === 'function') {
    const v = explicit(params || {});
    return v == null ? '' : String(v);
  }
  if (explicit != null && explicit !== '') {
    const s = String(explicit);
    if (need && s.indexOf('{' + need + '}') < 0) {
      warnOnce('need:' + key + ':' + s, '[texts] явная подпись для ' + key + ' без {' + need + '}: «' + s + '» — значение не попадёт на экран');
    }
    return format(s, params);
  }
  return t(key, params);
}
