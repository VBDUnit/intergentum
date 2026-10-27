// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* РЕЕСТР ВКЛАДОВ.

   Всё, что можно добавить в интерфейс, регистрируется по имени, а оболочка собирается из реестра:
     - представления (views): граф, дерево активностей, лента, консоль, …;
     - вклады в слоты (slots): кнопки, пункты меню, просмотрщики, … — слот = место в оболочке, вклад = запись.

   Сейчас регистрирует сам GUI. Замысел автора: модули системы смогут добавлять свои части сами — тогда меняется
   только источник регистраций, а устройство оболочки — нет.

   Договор представления (что возвращает factory):
     {
       mount(host)          — создать свой DOM в host (вызывается один раз),
       unmount()            — снять слушателей, отдать пулы, убрать DOM,
       onShow?()            — стало видно (вкладка выбрана, панель развёрнута),
       onHide?()            — стало не видно; невидимое представление не тратит такты,
     }
   Представление само подписывается на часы, шину и модель — реестр об этом не знает.

   Чего не делает
   - Не решает, где представление окажется на экране (это раскладка, layout/layout.js). */

const views = new Map();     // name → { title, shape, factory(params, ctx) }
const slots = new Map();     // slot → [{ id, order, … }]

export const Registry = {
  /* Представление. desc = { title, shape?: 'warm'|'cold', factory(params, ctx) → view }.
     title — ключ текста T(…) (строку получает тот, кто рисует: resolve) или обычная строка (приборы разработки). */
  defineView(name, desc) {
    if (views.has(name)) throw new Error('[registry] представление уже есть: ' + name);
    if (!desc || typeof desc.factory !== 'function') throw new Error('[registry] у представления нужен factory: ' + name);
    views.set(name, Object.assign({ title: name, shape: 'cold' }, desc));
  },
  hasView(name) { return views.has(name); },
  view(name) {
    const d = views.get(name);
    if (!d) throw new Error('[registry] нет представления: ' + name);
    return d;
  },
  createView(name, params, ctx) { return Registry.view(name).factory(params || {}, ctx || {}); },

  /* Вклад в слот. entry = { id, order?, … } — содержимое записи определяет тот, кто слот рисует. */
  contribute(slot, entry) {
    if (!entry || !entry.id) throw new Error('[registry] у вклада нужен id');
    let list = slots.get(slot);
    if (!list) slots.set(slot, list = []);
    if (list.some((e) => e.id === entry.id)) throw new Error('[registry] вклад уже есть: ' + slot + '/' + entry.id);
    list.push(Object.assign({ order: 0 }, entry));
    list.sort((a, b) => a.order - b.order);
  },
  slot(slot) { return slots.get(slot) || []; },
};
