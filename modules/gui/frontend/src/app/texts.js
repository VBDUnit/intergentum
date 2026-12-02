// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Тексты окна и переключателя языка. */

import { defineTexts } from '../core/lang/index.js';

export const vbdAboutTexts = defineTexts('vbdAbout', {
  title: { en: 'About {name}', ru: 'Об {name}' },
  version: { en: 'Version: {version}', ru: 'Версия: {version}' },
  subtitle: { en: 'Multimodal fractal\nsystem for agent swarms', ru: 'Роевая мультимодальная\nфрактальная агентная система' },
  author: { en: '© 2026 Dmitry Moskvin (VBDUnit)', ru: '© 2026 Dmitry Moskvin (VBDUnit)' },
  city: { en: 'Yekaterinburg', ru: 'Yekaterinburg' },
});

export const windowClockTexts = defineTexts('windowClock', {
  here: { ru: 'Здесь:', en: 'Frontend:' },
  server: { ru: 'Сервер:', en: 'Backend:' },
});

export const shellTexts = defineTexts('shell', {
  'brand.version': { en: 'alpha version', ru: 'alpha version' },
  'brand.label': { en: 'Intergentum {version}', ru: 'Intergentum {version}' },
  'left.show':    { en: 'Show left panel', ru: 'Показать левую панель' },
  'left.hide':    { en: 'Hide left panel', ru: 'Скрыть левую панель' },
  'window.new':   { en: 'New browser tab', ru: 'Новая вкладка браузера' },
  'window.hint': {
    en: '{title}. Open multiple tabs for the same system to work in different parts of the agent graph.',
    ru: '{title}. Откройте несколько вкладок одной системы, чтобы работать с разными областями графа агентов.',
  },
  'window.failed': { en: 'Could not open a new browser tab.', ru: 'Не удалось открыть новую вкладку браузера.' },
  'console.show': { en: 'Show console', ru: 'Показать консоль' },
  'console.hide': { en: 'Hide console', ru: 'Скрыть консоль' },
  // приборы стенда в консоли (поток, инспектор, часы, запись)
  'debug.show': { en: 'Debug: show test-bench instruments', ru: 'Отладка: показать приборы стенда' },
  'debug.hide': { en: 'Debug: hide test-bench instruments', ru: 'Отладка: спрятать приборы стенда' },
  'theme.light':  { en: 'Light theme', ru: 'Светлая тема' },
  'theme.dark':   { en: 'Dark theme', ru: 'Тёмная тема' },
});

export const langTexts = defineTexts('lang', {
  'menu.title':   { en: 'Interface language', ru: 'Язык интерфейса' },
  'auto':         { en: 'Same as backend ({name})', ru: 'Как у бекенда ({name})' },
  'auto.unknown': { en: 'Same as backend', ru: 'Как у бекенда' },
});

// язык ядра рядом с переключателем (значок (i)); {kernel}, {ui} — названия языков на языке интерфейса
export const kernelLangTexts = defineTexts('kernelLang', {
  'next': {
    en: 'The kernel runs in {kernel}. It will switch to {ui} after a kernel restart.',
    ru: 'Язык ядра — {kernel}. На {ui} ядро перейдёт после перезапуска.',
  },
  'pending': {
    en: 'The kernel runs in {kernel}. Asking it to switch to {ui}…',
    ru: 'Язык ядра — {kernel}. Прошу ядро перейти на {ui}…',
  },
  'refused': {
    en: 'The kernel runs in {kernel}. It did not accept the switch to {ui}: {reason}.',
    ru: 'Язык ядра — {kernel}. Ядро не приняло переход на {ui}: {reason}.',
  },
  'other': {
    en: 'The kernel runs in {kernel}. To ask it to switch to {ui}, choose the language in the menu again.',
    ru: 'Язык ядра — {kernel}. Чтобы ядро перешло на {ui}, выберите язык в меню ещё раз.',
  },
  'unsupported': {
    en: 'The kernel runs in {kernel}; it does not support {ui}.',
    ru: 'Язык ядра — {kernel}: {ui} ядро не поддерживает.',
  },
  // причины отказа (коды бекенда и канала команд); неизвестный код — 'reason.other' с текстом бекенда или кодом
  'reason.language_unsupported': { en: 'the language is not supported', ru: 'язык не поддерживается' },
  'reason.forbidden': { en: 'not allowed for this session', ru: 'этой сессии нельзя' },
  'reason.no_backend': { en: 'no connection to the backend', ru: 'нет связи с бекендом' },
  'reason.timeout': { en: 'the backend did not answer', ru: 'бекенд не ответил' },
  'reason.transport': { en: 'connection error', ru: 'ошибка связи' },
  'reason.other': { en: '{text}', ru: '{text}' },
});

// окно показывает мир модуля вместо живого (app/world-view.js); надпись и кнопку задаёт модуль, здесь — запасные
export const worldViewTexts = defineTexts('worldView', {
  banner: { en: 'The window shows the world of module {module}', ru: 'Окно показывает мир модуля {module}' },
  back: { en: 'To the live world', ru: 'К живому миру' },
  backHint: { en: 'Return the window to the current state of the system', ru: 'Вернуть окно к текущему состоянию системы' },
  linksPartial: { en: 'Some links are unavailable', ru: 'Часть связей недоступна' },
  linksUnavailable: { en: 'Links unavailable', ru: 'Связи недоступны' },
  blocked: { en: 'the window shows a module world — the live world cannot be changed from it', ru: 'окно показывает мир модуля — менять живой мир из него нельзя' },
});

// мир на паузе, а модуль своей надписи в полосу не дал (app/world-pause.js)
export const worldPauseTexts = defineTexts('worldPause', {
  banner: { en: 'The world is paused', ru: 'Мир приостановлен' },
  resume: { en: 'Resume work', ru: 'Возобновить работу' },
  resumeHint: { en: 'Agents and tools continue from where they stopped', ru: 'Агенты и тулы продолжат с того места, где остановились' },
});

// звук работы системы (app/sound-control.js, views/graph/sound.js)
export const soundTexts = defineTexts('sound', {
  button: { en: 'System sounds', ru: 'Звуки работы системы' },
  volume: { en: 'Volume', ru: 'Громкость' },
  off: { en: 'off', ru: 'выкл' },
  db: { en: 'dB', ru: 'дБ' },
  // названия звуковых тем (core/sound-themes.js: `title` темы — ключ отсюда)
  setScifiRandom: { en: 'Sci-fi, random', ru: 'Скайфай-рандом' },
  setScifiSame: { en: 'Sci-fi, even', ru: 'Скайфай-одинаково' },
  setScifiTick: { en: 'Sci-fi, ticking', ru: 'Скайфай-тиканье' },
  setBirds: { en: 'I have a cat', ru: 'У меня есть коты' },
});

// связи с бекендом нет (app/link-banner.js)
export const linkTexts = defineTexts('link', {
  offline: { en: 'No connection to the backend — reconnecting…', ru: 'Нет связи с бекендом — переподключаюсь…' },
  offlineHint: { en: 'The window tries again every few seconds; the world on screen is the last one received', ru: 'Окно пробует снова каждые несколько секунд; на экране — последний полученный мир' },
  badToken: { en: 'The window password is not accepted — open the fresh link from the GUI feed', ru: 'Пароль окна не принят — откройте свежую ссылку из ленты GUI' },
  badTokenHint: { en: 'The system was probably restarted and made a new password. The window no longer reconnects with the old one: every refusal briefly blocks all windows of this computer', ru: 'Скорее всего, систему перезапускали и пароль новый. Со старым окно больше не переподключается: каждый отказ ненадолго закрывает доступ всем окнам этого компьютера' },
});
