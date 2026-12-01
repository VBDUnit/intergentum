// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Модель формы настроек из копии настроек (канон v26.131): копия того же вида, что отдаёт команда read_settings модуля
// gui (здесь — от макета), черновик поверх, наборы сущностей целиком, секрет — только «задан ли».
// Запуск: node tests/frontend/settings-object.test.mjs
import { buildObjectModel, ENTITY_EDIT, RESET, dottedKey, setValueWithField, setValueWithAdded, setValueWithout, setValueRenamed, setValueDuplicated } from '../../modules/gui/frontend/src/files/settings/object-model.js';
import { createMockSettings } from '../../modules/gui/frontend/src/stream/mock/mock-settings.js';
import { evalWhen } from '../../modules/gui/frontend/src/files/settings/when.js';

let failed = 0;
const check = (cond, what, extra) => { if (!cond) { failed++; console.log('FAIL', what, extra ?? ''); } else console.log('ok  ', what); };

const mock = createMockSettings({ nowUs: () => 1e15, noProvider: false });
const copy = (target) => mock.read({ target }).value;

// 1. Ключи, секции, вкладки
{
  const inf = copy('inference');
  const m = buildObjectModel(inf);
  check(m.ok, 'модель собирается из копии');
  const set = m.sets.get('providers');
  check(set && !set.aot && set.entities.map((e) => e.name).join() === 'main,local,lmstudio,openrouter', 'набор провайдеров — именованные сущности', set && set.entities.map((e) => e.name));
  const token = set.entities[0].fields.find((f) => f.fieldName === 'token');
  check(token && token.type === 'secret' && token.k === 'providers.main.token', 'секрет сущности — тип secret, ключ через точку');
  const glob = buildObjectModel(copy('kernel/global'));
  check(glob.ok && glob.page.tabs.length > 0, 'вкладки — из шапки');
}

// 2. Черновик поверх копии
{
  const gui = copy('gui');
  const key = 'create_agent.empty_max';
  const entry = gui.settings.find((e) => e.key === key);
  const m0 = buildObjectModel(gui);
  const f0 = m0.fields.get(key);
  check(f0 && f0.value === entry.value && !f0.drafted, 'без черновика — значение копии');
  const m1 = buildObjectModel(gui, new Map([[key, entry.value + 3]]));
  const f1 = m1.fields.get(key);
  check(f1.value === entry.value + 3 && f1.changed && f1.drafted, 'черновик — новое значение, «изменено»');
  const m2 = buildObjectModel({ ...gui, settings: gui.settings.map((e) => (e.key === key ? { ...e, value: 9, changed: true } : e)) }, new Map([[key, RESET]]));
  check(m2.fields.get(key).value === entry.default && !m2.fields.get(key).changed, 'RESET — умолчание');
  check(m1.data.create_agent.empty_max === entry.value + 3, 'данные для when — с черновиком');
}

// 3. Наборы сущностей — новое значение целиком
{
  const m = buildObjectModel(copy('inference'));
  const set = m.sets.get('providers');
  const e = set.entities[0];
  const v1 = setValueWithField(set, e, 'base_url', 'http://x');
  check(v1[e.name].base_url === 'http://x' && Object.keys(v1).length === set.entities.length, 'поле сущности — набор целиком с новым полем');
  check(set.value[e.name].base_url !== 'http://x', 'копия не тронута');
  const v2 = setValueWithAdded(set, 'third');
  check(v2.third && !('token' in v2.third), 'новая сущность — умолчания шаблона, без секретов');
  const v3 = setValueWithout(set, e);
  check(!(e.name in v3) && Object.keys(v3).length === set.entities.length - 1, 'удалить сущность');
  const v4 = setValueRenamed(set, e, 'renamed');
  check(v4.renamed && !(e.name in v4) && Object.keys(v4)[0] === 'renamed', 'переименовать — на том же месте');
  const v5 = setValueDuplicated(set, e, 'copy');
  check(v5.copy && v5.copy.token === '', 'копия сущности — секрет пустой (не менять)');
  const users = buildObjectModel(copy('gui')).sets.get('server.users');
  check(users && users.aot, 'массив таблиц — набор без имён');
  const u2 = setValueWithAdded(users);
  check(Array.isArray(u2) && u2.length === users.entities.length + 1, 'массив таблиц — добавить элемент');
}

// 4. Ключ с точкой внутри части
check(dottedKey(['imports', 'lm.studio', 'enabled']) === 'imports."lm.studio".enabled', 'часть с точкой — в кавычках');

{
  const entry = (key, value, markup) => ({ key, path: [key], value, markup, entity_write: {
    writable: true, other_fields: false, fields: Object.fromEntries(Object.keys(markup.template).map((name) => [name, true])),
  } });
  const answer = { settings: [
    entry('devices', { a: { enabled: true }, b: { enabled: false } },
      { type: 'entities', catalog: 'devices', children: ['channels'], template: { enabled: { default: true } } }),
    entry('channels', {}, { type: 'entities', when: './enabled == true', template: {
      rule: { type: 'text', default: '', presets: [{ title: { en: 'Example', ru: 'Пример' }, text: 'a\nb' }] },
    } }),
  ], catalogs: { devices: { rows: { a: { children: { channels: { rows: [{ id: 'a.1', title: 'Channel' }] } } } } } } };
  const path = ['channels', 'a.1', 'rule'];
  const draft = new Map([[dottedKey(path), { [ENTITY_EDIT]: true, path, before: '', value: 'saved later\n' }],
    ['devices.a.enabled', { [ENTITY_EDIT]: true, path: ['devices', 'a', 'enabled'], before: true, value: false }]]);
  const model = buildObjectModel(answer, draft);
  const [a, b] = model.sets.get('devices').entities;
  const [channels] = a.children;
  const field = channels.entities[0].fields[0];
  check(model.page.children.length === 1 && channels.managed && b.children[0].entities.length === 0,
    'каталог вложен в нужную карточку и не выводится отдельным свитком');
  check(!evalWhen(channels.mk.when, model.data, a.scope) && evalWhen('devices.a.enabled == false', model.data)
    && answer.settings[0].value.a.enabled, 'оба вида условий учитывают черновик, копия остаётся прежней');
  check(field.value === 'saved later\n' && field.saved === '' && field.mk.presets[0].text === 'a\nb',
    'точечный черновик и текст шаблона сохраняют переводы строк');
}

{
  const answer = { settings: [{
    key: 'providers', path: ['providers'], value: { one: { known: true, legacy: 'old' } },
    markup: { type: 'entities', template: { known: { default: false } } },
    entity_write: { writable: true, other_fields: false, fields: { known: true } },
  }] };
  const set = buildObjectModel(answer).sets.get('providers');
  const [entity] = set.entities;
  const [known, legacy] = entity.fields;
  check(!known.mk.readonly && legacy.mk.readonly && !entity.canCopy,
    'разрешение ядра управляет полем, неизвестное поле видно только для чтения');
  check(setValueWithField(set, entity, 'known', false).one.legacy === 'old',
    'правка соседнего поля сохраняет значение старого поля');
  delete answer.settings[0].entity_write;
  const unavailable = buildObjectModel(answer).sets.get('providers');
  check(!unavailable.writable && unavailable.entities[0].fields.every(field => field.mk.readonly),
    'без разрешения ядра интерфейс оставляет набор доступным для просмотра');
}

console.log(failed ? `\n${failed} FAIL` : '\nвсё ok');
process.exitCode = failed ? 1 : 0;
