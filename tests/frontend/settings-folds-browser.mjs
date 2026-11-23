// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// node tests/frontend/run-content-browser.mjs --settings-folds
import { Lang } from '../../modules/gui/frontend/src/core/lang/index.js';
import { buildObjectModel } from '../../modules/gui/frontend/src/files/settings/object-model.js';
import { createFormRender } from '../../modules/gui/frontend/src/files/settings/form-render.js';

const toggleTitle = { ru: 'Включить', en: 'On' };
const section = (name) => ({ path: [name], markup: { title: name, collapsed: true } });
const field = (path, value, markup = {}) => ({ key: path.join('.'), path, value, markup,
  ...(markup.type === 'entities' ? { entity_write: { writable: true, other_fields: false,
    fields: Object.fromEntries(Object.keys(markup.template).map((name) => [name, true])) } } : {}),
});
const answer = {
  sections: ['main', 'ordered', 'ordinary', 'empty', 'unnamed'].map(section),
  settings: [
    field(['main', 'enabled'], true, { title: toggleTitle }),
    field(['main', 'count'], 3),
    field(['ordered', 'count'], 3),
    field(['ordered', 'enabled'], true, { title: toggleTitle }),
    field(['ordinary', 'enabled'], true, { title: 'Enabled' }),
    field(['empty', 'enabled'], true, { title: '' }),
    field(['unnamed', 'enabled'], true),
    field(['servers'], { first: {} }, { type: 'entities', catalog: 'servers', collapsed_items: true,
      template: { enabled: { default: true, title: toggleTitle } } }),
  ],
  catalogs: {
    servers: { rows: { first: { title: 'service_with_a_long_unbroken_name_to_fit', description: 'Tool description',
      status: 'Tool error' } } },
  },
};
const verify = (ok, message) => { if (!ok) throw new Error(message); };
const visible = (element) => !!element?.getClientRects().length;
const values = new Map();
Lang.define('en', 'English');
Lang.define('ru', 'Русский');
Lang.choose('en');
const view = createFormRender({ host: document.querySelector('#form'), source: {
  set(f, value) { values.set(f.k, value); refresh(); },
} });
function refresh() { view.setModel(buildObjectModel(answer, values)); }
function sections() { return [...view.root.querySelectorAll('.sform-sec')]; }
try {
  refresh();
  const [main, ordered, ordinary, empty, unnamed] = sections();
  const card = view.root.querySelector('.sform-ent');
  const fold = main.querySelector('.sform-sec__head');
  const mainSwitch = main.querySelector('[role="switch"]');
  const cardSwitch = card.querySelector('[role="switch"]');
  verify(visible(mainSwitch) && visible(cardSwitch) && visible(empty.querySelector('[role="switch"]')),
    'A first switch with an eligible title stays visible while the group is folded');
  verify([ordered, ordinary, unnamed].every((item) => !item.querySelector('[role="switch"]') &&
    !visible(item.querySelector('.ctrl-toggle'))), 'Field order, other titles and omitted titles retain their layout');
  verify(!visible(main.querySelector('.sform-field__label')) && mainSwitch.getAttribute('aria-label').includes('main'),
    'The switch has only an accessible label');
  const title = card.querySelector('.sform-ent__name').getBoundingClientRect();
  const control = cardSwitch.getBoundingClientRect();
  verify(control.left >= title.right && control.top < title.bottom && control.bottom > title.top,
    'The narrow card keeps its switch to the right of the name on the same row');
  verify(!visible(card.querySelector('.sform-ent__summary')), 'The card keeps description and error under the fold');
  card.querySelector('.sform-ent__toggle').click();
  verify([...card.querySelectorAll('.sform-ent__summary')].every(visible), 'Opening the card reveals its description and error');

  mainSwitch.click();
  verify(mainSwitch.getAttribute('aria-checked') === 'false' && values.get('main.enabled') === false
    && fold.getAttribute('aria-expanded') === 'false', 'Changing the setting uses the ordinary edit path and preserves the fold');
  fold.click();
  verify(fold.getAttribute('aria-expanded') === 'true' && main.querySelectorAll('.ctrl-toggle').length === 1,
    'Opening the section keeps one switch');
  Lang.choose('ru');
  const localized = sections()[0].querySelector('[role="switch"]');
  verify(localized.getAttribute('aria-label').includes('Включить') && localized.getAttribute('aria-checked') === 'false',
    'Switch placement and value survive a locale change');
  globalThis.contentTestDone = { ok: true };
} catch (error) {
  globalThis.contentTestDone = { ok: false, reason: error.message };
} finally {
  view.destroy();
}
