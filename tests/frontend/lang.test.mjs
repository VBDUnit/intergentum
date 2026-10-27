// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Язык интерфейса: центр (тексты, откат, множественное число, ссылки, форматы) и сторожа правил
//: паритет языков, нет вписанных надписей, нет неизвестных и мёртвых ключей.
// Запуск: node tests/frontend/lang.test.mjs
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join, dirname, relative, resolve as resolvePath } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

import { FRONTEND as ROOT } from './paths.mjs';
const SRC = join(ROOT, 'src');
let failed = 0, warned = 0;
const check = (cond, what, detail) => {
  if (!cond) { failed++; console.log('FAIL', what); if (detail) console.log('     ' + detail); } else console.log('ok  ', what);
};
const warn = (what) => { warned++; console.log('warn', what); };

// тихий console.warn центра (откат на ключ предупреждает — это ожидаемо в тестах ниже)
const realWarn = console.warn; let lastWarn = null;
console.warn = (...a) => { lastWarn = a.join(' '); };

const L = await import(pathToFileURL(join(SRC, 'core/lang/index.js')).href);
const { Lang, defineTexts, addLayer, t, Texts, T, resolve, format } = L;
const { defineLanguages } = await import(pathToFileURL(join(SRC, 'lang/index.js')).href);
defineLanguages();

// ---------------------------------------------------------------------------------------------------------------
// 1. Центр

{
  const k = defineTexts('zzTest', {
    hello: { en: 'Hello, {name}!', ru: 'Привет, {name}!' },
    onlyEn: { en: 'English only' },
    items: { en: { one: '{n} item', other: '{n} items' }, ru: { one: '{n} штука', few: '{n} штуки', many: '{n} штук', other: '{n} штуки' } },
  });
  check(k.hello === 'zzTest.hello', 'defineTexts отдаёт ключи с пространством');
  let dup = false; try { defineTexts('zzTest', { hello: { en: 'x' } }); } catch (e) { dup = true; }
  check(dup, 'повторный ключ — ошибка');
  let badNs = false; try { defineTexts('Bad-NS', { a: { en: 'x' } }); } catch (e) { badNs = true; }
  check(badNs, 'плохое имя пространства — ошибка');
  check(t(k.hello, { name: 'Ann' }, 'ru') === 'Привет, Ann!' && t(k.hello, { name: 'Ann' }, 'en') === 'Hello, Ann!', 'подстановки');
  check(t(k.onlyEn, null, 'ru') === 'English only', 'нет перевода → английский');
  lastWarn = null;
  check(t('zzTest.nope', null, 'ru') === 'zzTest.nope' && /zzTest\.nope/.test(lastWarn || ''), 'нет текста → ключ и предупреждение');
  check(t(k.items, { n: 1 }, 'ru') === '1 штука' && t(k.items, { n: 3 }, 'ru') === '3 штуки' && t(k.items, { n: 5 }, 'ru') === '5 штук'
    && t(k.items, { n: 21 }, 'ru') === '21 штука', 'множественное число: русский');
  check(t(k.items, { n: 1 }, 'en') === '1 item' && t(k.items, { n: 2 }, 'en') === '2 items', 'множественное число: английский');
  addLayer('de', { 'zzTest.hello': 'Hallo, {name}!' });
  check(t(k.hello, { name: 'X' }, 'de') === 'Hallo, X!', 'слой одного языка');
  let badLayer = false; try { addLayer('de', { 'zzTest.unknown': 'x' }); } catch (e) { badLayer = true; }
  check(badLayer, 'слой с неизвестным ключом — ошибка');
  const ref = T(k.hello, { name: 'B' });
  Lang.choose('en');
  check(resolve(ref) === 'Hello, B!' && resolve('raw data') === 'raw data' && resolve(null) === '', 'ссылка T и resolve; строка — данные');
  Lang.choose('ru');
  check(Lang.current() === 'ru' && resolve(ref) === 'Привет, B!', 'выбор пользователя меняет текущий язык');
  const inner = defineTexts('zzTest2', { why: { en: 'no access', ru: 'нет доступа' }, outer: { en: 'Refused: {reason}.', ru: 'Отказ: {reason}.' } });
  check(t(inner.outer, { reason: T(inner.why) }, 'ru') === 'Отказ: нет доступа.' && t(inner.outer, { reason: T(inner.why) }, 'en') === 'Refused: no access.', 'вложенная ссылка в параметре переводится вместе с текстом');
  Lang.choose('xx');
  check(Lang.choice() === 'auto', 'неизвестный язык — «как у бекенда»');
  Lang.setBackend('en');
  check(Lang.current() === 'en', '«как у бекенда»: язык ядра');
  Lang.setBackend('fr');
  check(Lang.current() !== 'fr', 'язык ядра, которого нет у интерфейса, не выбирается');
  Lang.choose('ru');
  check(format.number(1234.5) === new Intl.NumberFormat('ru').format(1234.5), 'формат числа по языку');
  check(/кБ|КБ|kB|KB/.test(format.bytes(2048)), 'размер в байтах', format.bytes(2048));
  check(Lang.info('ru').short === 'Рус' && Lang.info('en').short === 'Eng', 'короткие названия языков (Р-5)');
}

// ---------------------------------------------------------------------------------------------------------------
// 2. Файлы

const walk = (dir) => readdirSync(dir).flatMap((n) => {
  const p = join(dir, n);
  return statSync(p).isDirectory() ? walk(p) : (p.endsWith('.js') ? [p] : []);
});
const files = walk(SRC);
const rel = (p) => relative(SRC, p).split('\\').join('/');
const textsFiles = files.filter((p) => p.endsWith('/texts.js') || p.endsWith('\\texts.js'));

// тексты фич — импортом (регистрация при импорте)
for (const f of textsFiles) await import(pathToFileURL(f).href);
const langs = Lang.available().map((l) => l.code);
const appKeys = Texts.keys().filter((k) => !k.startsWith('zzTest'));

// 3. Паритет
{
  const holes = [], params = [], plurals = [];
  const names = (s) => [...String(s).matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort().join(',');
  for (const key of appKeys) {
    const e = Texts.entry(key);
    let ref = null;
    for (const code of langs) {
      const v = e[code];
      if (v === undefined || v === '') { holes.push(`${key} [${code}]`); continue; }
      if (typeof v === 'object') {
        const need = new Intl.PluralRules(code).resolvedOptions().pluralCategories;
        const miss = need.filter((c) => !(c in v));
        if (miss.length) plurals.push(`${key} [${code}]: нет ${miss.join(', ')}`);
        for (const c of Object.keys(v)) { const n = names(v[c]); if (ref === null) ref = n; else if (n !== ref) params.push(`${key} [${code}.${c}]`); }
      } else {
        const n = names(v); if (ref === null) ref = n; else if (n !== ref) params.push(`${key} [${code}]`);
      }
    }
  }
  check(appKeys.length > 0, `тексты фич найдены: ${appKeys.length} ключей в ${textsFiles.length} файлах, языки ${langs.join(', ')}`);
  check(!holes.length, 'у всех языков все тексты', holes.join('; '));
  check(!params.length, 'во всех языках одинаковые {подстановки}', params.join('; '));
  check(!plurals.length, 'множественное число — все категории языка', plurals.join('; '));
}

// ---------------------------------------------------------------------------------------------------------------
// 4. Код: литералы без комментариев

// Простой разбор JS: отделяет комментарии, строки, шаблоны и регулярные выражения. Для сторожа хватает.
function scan(src) {
  const out = { code: '', strings: [] };   // code — без комментариев и с пустыми строками на месте литералов
  let i = 0, line = 1, prev = '';
  const n = src.length;
  const regexOk = () => /[(,=:[!&|?{};+\-*%<>~^]$/.test(prev) || prev === '' || /\b(return|typeof|case|in|of|delete|void|throw|new)$/.test(out.code.trimEnd());
  while (i < n) {
    const c = src[i], d = src[i + 1];
    if (c === '/' && d === '/') { while (i < n && src[i] !== '\n') i++; continue; }
    if (c === '/' && d === '*') { const e = src.indexOf('*/', i + 2); const chunk = src.slice(i, e < 0 ? n : e + 2); line += (chunk.match(/\n/g) || []).length; out.code += '\n'.repeat((chunk.match(/\n/g) || []).length); i = e < 0 ? n : e + 2; continue; }
    if (c === '\'' || c === '"' || c === '`') {
      const q = c, start = line; let j = i + 1, s = '';
      while (j < n && src[j] !== q) {
        if (src[j] === '\\') { s += src[j] + src[j + 1]; j += 2; continue; }
        if (q === '`' && src[j] === '$' && src[j + 1] === '{') {   // выражение внутри шаблона — пропускаем по скобкам
          let depth = 1; j += 2; s += '${';
          while (j < n && depth) { if (src[j] === '{') depth++; else if (src[j] === '}') depth--; if (src[j] === '\n') line++; j++; }
          s += '}'; continue;
        }
        if (src[j] === '\n') line++;
        s += src[j]; j++;
      }
      out.strings.push({ s, line: start, at: out.code.length });
      out.code += q + q; prev = q; i = j + 1; continue;
    }
    if (c === '/' && regexOk()) {
      let j = i + 1, cls = false;
      while (j < n && (src[j] !== '/' || cls)) { if (src[j] === '\\') j++; else if (src[j] === '[') cls = true; else if (src[j] === ']') cls = false; if (src[j] === '\n') break; j++; }
      j++; while (j < n && /[a-z]/i.test(src[j])) j++;
      out.code += '/r/'; prev = '/'; i = j; continue;
    }
    if (c === '\n') line++;
    out.code += c;
    if (!/\s/.test(c)) prev = c;
    i++;
  }
  return out;
}

// Где надписи разрешены вписанными: тексты, слои языков, приборы консоли (Р-6), контур 1 (stream/, world/ — разбор
// кадров и модель в воркере: DOM у них нет, их тексты — диагностика для журнала и инспектора, то есть для приборов
// разработки; генератор макета там же — его слова — данные). Если контур 1 когда-нибудь начнёт говорить с человеком,
// он отдаёт код, а надпись по коду — в texts.js представления.
const EXEMPT = [/\/texts\.js$/, /^lang\//, /^views\/console\//, /^views\/placeholder\/clock-stats-view\.js$/, /^stream\//, /^world\//];
const exempt = (r) => EXEMPT.some((re) => re.test(r));
const CYR = /[А-Яа-яЁё]/;
// диагностика для разработчика (консоль, исключения) — не интерфейс
const isDiag = (code, at) => /(console\.(log|warn|error|info|debug)|throw\s+new\s+\w*Error|new\s+\w*Error|Error)\s*\([^;]*$/.test(code.slice(Math.max(0, at - 400), at));

{
  const bad = [], badLatin = [];
  for (const f of files) {
    const r = rel(f);
    if (exempt(r)) continue;
    const { code, strings } = scan(readFileSync(f, 'utf8'));
    for (const lit of strings) {
      if (CYR.test(lit.s) && !isDiag(code, lit.at)) bad.push(`${r}:${lit.line} «${lit.s.slice(0, 50)}»`);
    }
    // латиница прямо в надпись: el.textContent = 'Text', title = 'Text', placeholder = 'Text', setAttribute('title', 'Text')
    const re = /\.(textContent|innerText|title|placeholder)\s*=\s*(['"`])/g;
    let m;
    while ((m = re.exec(code))) {
      const lit = strings.find((x) => x.at === m.index + m[0].length - 1);
      if (lit && /[A-Za-z]{2,}/.test(lit.s)) badLatin.push(`${r} «${lit.s.slice(0, 40)}»`);
    }
    const re2 = /setAttribute\(\s*''\s*,\s*(['"`])/g;
    while ((m = re2.exec(code))) {
      const lit = strings.find((x) => x.at === m.index + m[0].length - 1);
      const name = strings.find((x) => x.at === m.index + 'setAttribute('.length + (code.slice(m.index + 13).match(/^\s*/)[0].length));
      if (lit && name && /^(title|aria-label|placeholder|alt)$/.test(name.s) && /[A-Za-z]{2,}/.test(lit.s)) badLatin.push(`${r} «${lit.s.slice(0, 40)}»`);
    }
  }
  check(!bad.length, 'нет вписанных надписей кириллицей вне текстов (кроме диагностики и исключений)', bad.join('\n     '));
  check(!badLatin.length, 'нет вписанных латинских надписей в textContent / title / placeholder', badLatin.join('\n     '));
}

// ---------------------------------------------------------------------------------------------------------------
// 5. Ключи: неизвестные (ошибка) и мёртвые (предупреждение)

{
  // экспорт texts.js → пространство: export const graphTexts = defineTexts('graph', …)
  const nsOf = new Map();   // «путь texts.js|имя экспорта» → пространство
  for (const f of textsFiles) {
    for (const m of readFileSync(f, 'utf8').matchAll(/export\s+const\s+(\w+)\s*=\s*defineTexts\(\s*'([^']+)'/g)) nsOf.set(f + '|' + m[1], m[2]);
  }
  const used = new Set(), unknown = [];
  const keyRe = /^[a-z][a-zA-Z0-9]*(\.[a-zA-Z0-9_]+)+$/;
  for (const f of files) {
    const r = rel(f);
    const src = readFileSync(f, 'utf8');
    const { code, strings } = scan(src);
    // t('…') / T('…') — ключ строкой
    for (const m of code.matchAll(/\b[tT]\(\s*(['"])/g)) {
      const lit = strings.find((x) => x.at === m.index + m[0].length - 1);
      if (!lit || !keyRe.test(lit.s)) continue;
      used.add(lit.s);
      if (!Texts.has(lit.s)) unknown.push(`${r}: ${lit.s}`);
    }
    // имена из texts.js: import { graphTexts as G } from './texts.js' → G.overview, G['a.b']
    for (const m of src.matchAll(/import\s*\{([^}]*)\}\s*from\s*'([^']*texts\.js)'/g)) {
      const file = resolvePath(dirname(f), m[2]);
      for (const part of m[1].split(',')) {
        const [exp, loc] = part.trim().split(/\s+as\s+/).map((x) => x.trim());
        if (!exp) continue;
        const ns = nsOf.get(file + '|' + exp);
        if (!ns) continue;
        const local = loc || exp;
        // ключи, собранные из кода по семейству ('reason.' + код): строка, оканчивающаяся точкой, покрывает семейство
        for (const lit of strings) if (/^[A-Za-z0-9_.]+\.$/.test(lit.s)) for (const k of Texts.keys()) if (k.startsWith(ns + '.' + lit.s)) used.add(k);
        const accRe = new RegExp(`\\b${local}(?:\\.([A-Za-z0-9_]+)|\\[(['"])([^'"]+)\\2\\])`, 'g');
        for (const a of src.matchAll(accRe)) {
          const key = ns + '.' + (a[1] || a[3]);
          used.add(key);
          if (!Texts.has(key)) unknown.push(`${r}: ${local}${a[1] ? '.' + a[1] : `['${a[3]}']`} → ${key}`);
        }
      }
    }
    // любые строки, равные ключу (ссылки T(…) в описаниях, ключи в данных)
    for (const lit of strings) if (Texts.has(lit.s)) used.add(lit.s);
  }
  check(!unknown.length, 'нет ссылок на необъявленные тексты', unknown.join('\n     '));
  const dead = appKeys.filter((k) => !used.has(k));
  if (dead.length) warn('тексты, на которые никто не ссылается: ' + dead.join(', '));
  else console.log('ok   мёртвых текстов нет');
}

console.warn = realWarn;
console.log(failed ? `\nПРОВАЛЕНО: ${failed}` : `\nвсё прошло${warned ? ` (предупреждений: ${warned})` : ''}`);
process.exit(failed ? 1 : 0);
