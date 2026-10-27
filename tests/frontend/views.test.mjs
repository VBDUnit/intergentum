// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Реестр видов файла: выбор по осям, два шага, «Открыть как…», память выбора.
// Виды — заглушки с теми же условиями, что у встроенных (src/files/views/*-view.js): сами виды тянут DOM либы.
import { registerView, plan, choose, remember } from '../../modules/gui/frontend/src/files/views/registry.js';

let fails = 0;
const check = (ok, what) => { if (!ok) { fails++; console.log('FAIL', what); } };

const store = new Map();
globalThis.localStorage = { getItem: (k) => (store.has(k) ? store.get(k) : null), setItem: (k, v) => store.set(k, String(v)), removeItem: (k) => store.delete(k) };

registerView({ id: 'link', title: 'link', match: { kind: 'l' }, needs: 'none' });
registerView({ id: 'md', title: 'md', match: { ext: ['md', 'markdown'], text: true }, needs: 'text', covers: ['text'] });
registerView({ id: 'image', title: 'image', match: [{ mime: 'image/*' }, { ext: ['svg'] }], needs: 'bytes' });
registerView({ id: 'text', title: 'text', match: { text: true }, needs: 'text' });
registerView({ id: 'download', title: 'download', match: {}, needs: 'none', fallback: true, priority: -1 });
registerView({ id: 'settings-form', title: 'form', match: { role: 'settings' }, needs: 'text' });

const d = (o) => ({ kind: 'f', name: '', ext: '', root: 'w', path: '', role: null, text: undefined, mime: undefined, ...o });
const ids = (c) => c.list.map((v) => v.id).join(',');

// md: сначала текст, потом md; «Открыть как» — md, текст
let x = d({ name: 'README.md', ext: 'md' });
check(plan(x) === 'text', 'md: читать текст');
x.text = true;
let c = choose(x);
check(c.view.id === 'md' && ids(c) === 'md', 'md: вид md, «Текст» закрыт своей разметкой md — ' + ids(c));

// png: текст отказал → байты → картинка; текстовых видов нет, запасной «Скачать» не в списке
x = d({ name: 'a.png', ext: 'png' });
check(plan(x) === 'text', 'png: сначала дешёвый текст');
x.text = false; x.mime = 'image/png';
c = choose(x);
check(c.view.id === 'image' && ids(c) === 'image', 'png: картинка — ' + ids(c));

// svg: по расширению сразу байты; «Открыть как» — картинка и текст
x = d({ name: 'logo.svg', ext: 'svg' });
check(plan(x) === 'bytes', 'svg: байты');
x.mime = 'image/svg+xml';
c = choose(x);
check(c.view.id === 'image' && ids(c) === 'image,text', 'svg: картинка, можно текстом — ' + ids(c));

// обычный текст: тип содержимого неизвестен → картинка не предлагается
x = d({ name: 'notes.txt', ext: 'txt', text: true });
c = choose(x);
check(c.view.id === 'text' && ids(c) === 'text', 'txt: только текст — ' + ids(c));

// двоичный без картинки — «Скачать»
x = d({ name: 'a.bin', ext: 'bin', text: false, mime: 'application/octet-stream' });
c = choose(x);
check(c.view.id === 'download', 'bin: скачать');

// ссылка — сразу, без чтения
x = d({ kind: 'l', name: 'link' });
check(plan(x) === 'none' && choose(x).view.id === 'link', 'ссылка: без чтения');

// настройки: роль весит больше расширения; «Открыть как» — форма и текст
x = d({ name: 'settings.toml', ext: 'toml', root: 's', role: { kind: 'settings', of: 'module', name: 'files' }, text: true });
c = choose(x);
check(c.view.id === 'settings-form' && ids(c) === 'settings-form,text', 'настройки: форма, текст — ' + ids(c));
// тот же toml без роли — текст
c = choose(d({ name: 'other.toml', ext: 'toml', text: true }));
check(c.view.id === 'text', 'toml без роли — текст');

// память выбора: md → текст для всех md; «по умолчанию» снимает
x = d({ name: 'A.md', ext: 'md', text: true });
c = choose(x);
// память выбора: настройки → текст для всех файлов настроек; «по умолчанию» снимает
const sd = (n) => d({ name: 'settings.toml', ext: 'toml', root: 's', role: { kind: 'settings', of: 'module', name: n }, text: true });
c = choose(sd('a'));
remember(c.rule, 'text');
check(choose(sd('b')).view.id === 'text', 'память: другой файл настроек открыт текстом');
check(choose(d({ name: 'A.md', ext: 'md', text: true })).view.id === 'md', 'память настроек не трогает md');
remember(c.rule, null);
check(choose(sd('b')).view.id === 'settings-form', 'по умолчанию — снова форма');

console.log(fails ? `views: ${fails} FAIL` : 'views: ok');
process.exit(fails ? 1 : 0);
