// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ТЕМА — одна на всё приложение.

   Тема ставится атрибутом data-theme="dark|light" на корень документа (там же форма по умолчанию — data-shape="warm") — так её видят токены библиотеки контролов
   и стили оболочки. Движок графа держит свою тему сам (engine.dom._applyTheme) — представление графа подписано
   на смену темы и переключает движок. Любое другое представление со своей темой делает так же: Theme.watch(fn).

   Выбор запоминается у пользователя (localStorage — удобство одного браузера, не данные системы; если хранилище
   недоступно, работаем без него).

   Чего не делает
   - Не знает, какие цвета у темы: палитры — токены библиотеки (vendor/controls/l2/tokens.css), оболочки
     (src/styles/app.css) и движка. */

const KEY = 'intergentum.theme';
const subs = new Set();
let current = read() || 'dark';

function read() {
  try { const v = localStorage.getItem(KEY); return v === 'light' || v === 'dark' ? v : null; } catch (e) { return null; }
}
function write(v) { try { localStorage.setItem(KEY, v); } catch (e) { /* хранилище недоступно — не запоминаем */ } }

function apply() { document.documentElement.dataset.theme = current; }
apply();
// Форма по умолчанию — warm (скруглённая): её видят и всплывающие контролы либы, которые живут в body (палитра цвета,
// выпадашки), — без неё у них радиусы не определены и всё квадратное. Свою форму участки ставят сами (панели, ноды).
document.documentElement.dataset.shape = 'warm';

export const Theme = {
  get() { return current; },
  set(name) {
    if (name !== 'dark' && name !== 'light') throw new Error('[theme] неизвестная тема: ' + name);
    if (name === current) return;
    current = name;
    apply();
    write(name);
    for (const fn of subs) { try { fn(name); } catch (e) { console.error('[theme] подписчик упал:', e); } }
  },
  toggle() { Theme.set(current === 'dark' ? 'light' : 'dark'); },
  /* fn(name) — зовётся при смене темы. Возвращает отписку. Текущую тему подписчик берёт сам через get(). */
  watch(fn) { subs.add(fn); return () => subs.delete(fn); },
};
