// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Форма настроек: разбор TOML с позициями, разметка #@, модель формы, правки текста.
// Правка меняет только своё место: остальной текст — байт в байт. Запуск: node tests/frontend/settings.test.mjs
import { parse } from '../../modules/gui/frontend/src/files/settings/toml-cst.js';
import { buildModel } from '../../modules/gui/frontend/src/files/settings/model.js';
import { setValue, setVariant, addEntity, removeEntity, renameEntity, duplicateEntity, applyEdits, literal } from '../../modules/gui/frontend/src/files/settings/edit.js';
import { createMockSettings } from '../../modules/gui/frontend/src/stream/mock/mock-settings.js';

let failed = 0;
const check = (c, what, d) => { if (!c) { failed++; console.log('FAIL', what, d ?? ''); } };

// --- разбор ---
let r = parse('a = 1\n[b]\nc = "x" # хвост\n[[d]]\ne = [1, 2,\n  3]\n');
check(r.ok && r.data.b.c === 'x' && r.data.d[0].e.length === 3, 'разбор: данные');
const kv = r.items.find((x) => x.type === 'kv' && x.key[0] === 'c');
check(kv && 'a = 1\n[b]\nc = "x" # хвост\n[[d]]\ne = [1, 2,\n  3]\n'.slice(kv.value.from, kv.value.to) === '"x"', 'разбор: место значения');
r = parse('a = 1\na = 2\n');
check(!r.ok && r.error.line === 2, 'повтор ключа — ошибка в строке 2', JSON.stringify(r.error));
r = parse('[a]\nx = 1\n\n[b\n');
check(!r.ok && r.error.line === 4, 'незакрытый заголовок — строка 4', JSON.stringify(r.error));
r = parse('d = 2026-02-30\n');
check(!r.ok, '30 февраля — ошибка');
r = parse('s = """\nстрока\nдве"""\nt = \'\'\'сырая\\n\'\'\'\n');
check(r.ok && r.data.s === 'строка\nдве' && r.data.t === 'сырая\\n', 'многострочные строки');

// --- модель на файлах макета ---
const ms = createMockSettings({ nowUs: () => 1e15 });
const text = (id) => ms.readText({ id }).value.text;
for (const f of ms.list().value.files) {
  if (!f.access) continue;
  const m = buildModel(text(f.id));
  check(m.ok && m.errors.length === 0, 'модель: ' + f.id, JSON.stringify(m.error || m.errors));
}
const g = text('settings:gui');
let m = buildModel(g);
const port = m.fields.get('server.port');
check(port && port.type === 'int' && port.value === 9090 && port.def === 8080 && port.changed, 'порт: значение, умолчание, «изменено»');
check(m.page.title && m.page.title.ru === 'Интерфейс (GUI)', 'шапка: название модуля');
const users = m.sets.get('server.users');
check(users && users.aot && users.entities.length === 1 && users.entities[0].fields.some((x) => x.type === 'secret'), 'пользователи: массив таблиц, токен — секрет');
const kern = m.page.children.find((x) => x.kind === 'section' && x.kernel);
check(kern && m.page.children[m.page.children.length - 1] === kern, 'секция ядра [module] — последней');

// --- правки: только своё место ---
let out = applyEdits(g, setValue(g, m, port, 7070));
check(out === g.replace('port = 9090', 'port = 7070'), 'значение: заменено только число');
out = applyEdits(g, setValue(g, m, m.fields.get('look.gui_color'), '#FF0000'));
check(out === g.replace('gui_color = "#4169E1"', 'gui_color = "#FF0000"'), 'цвет: только строка');
// строка с кавычкой и переводом
const inf = text('settings:inference');
m = buildModel(inf);
const temp = m.fields.get('sampling.temperature');
out = applyEdits(inf, setValue(inf, m, temp, 1));
check(out.includes('temperature = 1.0\n'), 'float остаётся float: 1 → 1.0');
check(literal('a"b\\c', 'string') === '"a\\"b\\\\c"', 'экранирование строки');
check(literal("x'y", 'string', { kind: 'string', raw: "'old'" }) === '"x\'y"', 'литеральная с апострофом → базовая');
check(literal('abc', 'string', { kind: 'string', raw: "'old'" }) === "'abc'", 'литеральная остаётся литеральной');

// ключа нет в файле → строка в секцию
const glob = text('settings:kernel/global');
m = buildModel(glob);
const fake = { ...m.fields.get('logs.level'), node: null, kv: null, key: ['rotate'], path: ['logs', 'rotate'], type: 'bool' };
out = applyEdits(glob, setValue(glob, m, fake, true));
check(out.includes('keep_hours = 168\nrotate = true\n') && buildModel(out).fields.get('logs.rotate').value === true, 'нет ключа — вписан в конец секции');

// сущности: добавить / переименовать / дублировать / удалить
m = buildModel(inf);
const prov = m.sets.get('providers');
out = applyEdits(inf, addEntity(inf, m, prov, 'backup'));
let m2 = buildModel(out);
const nextNames = [...prov.entities.map((e) => e.name), 'backup'];
check(m2.ok && m2.sets.get('providers').entities.map((e) => e.name).join() === nextNames.join(), 'добавить провайдера в конец набора', m2.ok ? m2.sets.get('providers').entities.map((e) => e.name).join() : JSON.stringify(m2.error));
check(m2.ok && m2.data.providers.backup.family === 'OPENAI_CHAT', 'добавить: умолчания шаблона');
out = applyEdits(inf, renameEntity(inf, m, prov, prov.entities[1], 'my local'));
m2 = buildModel(out);
check(m2.ok && m2.data.providers['my local'] && out.includes('[providers."my local"]'), 'переименовать: имя в кавычках');
out = applyEdits(inf, duplicateEntity(inf, m, prov, prov.entities[0], 'main2'));
m2 = buildModel(out);
check(m2.ok && m2.data.providers.main2.base_url === 'https://demo.lyrics', 'дублировать');
out = applyEdits(inf, removeEntity(inf, m, prov, prov.entities[0]));
m2 = buildModel(out);
check(m2.ok && !m2.data.providers.main && m2.data.providers.local && m2.errors.length === 0, 'удалить именованную');
// массив таблиц: удалить последний — разметка остаётся «про запас», набор пуст; добавить — снова есть
m = buildModel(g);
out = applyEdits(g, removeEntity(g, m, m.sets.get('server.users'), m.sets.get('server.users').entities[0]));
m2 = buildModel(out);
check(m2.ok && m2.errors.length === 0 && m2.sets.get('server.users') && m2.sets.get('server.users').entities.length === 0 && m2.fields.get('look.gui_color'), 'удалить последнего пользователя — набор пуст, разметка жива', m2.ok ? JSON.stringify(m2.errors) : JSON.stringify(m2.error));
const out2 = applyEdits(out, addEntity(out, m2, m2.sets.get('server.users')));
const m3 = buildModel(out2);
check(m3.ok && m3.sets.get('server.users').entities.length === 1 && Array.isArray(m3.data.server.users), 'добавить пользователя в пустой набор', m3.ok ? '' : JSON.stringify(m3.error) + '\n' + out2);

// вариант: смена политики убирает поля прежней и вписывает поля новой с умолчаниями
const fs1 = text('settings:files');
m = buildModel(fs1);
const pol = m.fields.get('locks.policy');
check(pol && pol.type === 'variant' && m.fields.get('locks.params.max_wait_s').type === 'duration', 'вариант: переключатель и поле варианта с его разметкой');
check(m.fields.get('locks.params.max_wait_s').title.ru === 'Предел ожидания', 'вариант: подпись поля — из разметки варианта');
out = applyEdits(fs1, setVariant(fs1, m, pol, 'priority'));
m2 = buildModel(out);
check(m2.ok && m2.data.locks.policy === 'priority' && m2.data.locks.params.levels === 3 && m2.data.locks.params.starvation_guard === true && !('max_wait_s' in m2.data.locks.params), 'вариант: priority — поля сменились', m2.ok ? JSON.stringify(m2.data.locks) : JSON.stringify(m2.error));
check(m2.ok && m2.fields.get('locks.params.levels').title.ru === 'Уровней приоритета' && m2.errors.length === 0, 'вариант: у новых полей своя разметка');
const back = applyEdits(out, setVariant(out, m2, m2.fields.get('locks.policy'), 'fair'));
check(back === fs1, 'вариант туда и обратно — файл байт в байт', JSON.stringify(back.slice(-120)));

console.log(failed ? `settings: ${failed} FAIL` : 'settings: ok');
process.exit(failed ? 1 : 0);
