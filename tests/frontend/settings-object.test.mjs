// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Модель формы настроек из копии настроек (канон v26.131): копия того же вида, что отдаёт команда read_settings модуля
// gui (здесь — от макета), черновик поверх, наборы сущностей целиком, секрет — только «задан ли».
// Запуск: node tests/frontend/settings-object.test.mjs
import { buildObjectModel, RESET, dottedKey, setValueWithField, setValueWithAdded, setValueWithout, setValueRenamed, setValueDuplicated } from '../../modules/gui/frontend/src/files/settings/object-model.js';
import { createMockSettings } from '../../modules/gui/frontend/src/stream/mock/mock-settings.js';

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
  check(set && !set.aot && set.entities.length === 2, 'набор провайдеров — именованные сущности', set && set.entities.map((e) => e.name));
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
  check(v1[e.name].base_url === 'http://x' && Object.keys(v1).length === 2, 'поле сущности — набор целиком с новым полем');
  check(set.value[e.name].base_url !== 'http://x', 'копия не тронута');
  const v2 = setValueWithAdded(set, 'third');
  check(v2.third && !('token' in v2.third), 'новая сущность — умолчания шаблона, без секретов');
  const v3 = setValueWithout(set, e);
  check(!(e.name in v3) && Object.keys(v3).length === 1, 'удалить сущность');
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

console.log(failed ? `\n${failed} FAIL` : '\nвсё ok');
process.exitCode = failed ? 1 : 0;
