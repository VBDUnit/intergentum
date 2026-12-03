// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Тексты формы настроек. Подписи ключей — данные (разметка #@ файла), не здесь; здесь —
   рамка формы, секции ядра, ошибки разбора TOML. */

import { defineTexts, t } from '../../core/lang/index.js';

export const settingsTexts = defineTexts('settingsForm', {
  sectionSwitchTitle: { en: 'On', ru: 'Включить' },
  viewForm: { en: 'Interface', ru: 'Интерфейс' },
  // секции ядра (навык modules §7) — разметку к ним знает GUI
  'k.module': { en: 'Module in the system', ru: 'Модуль в системе' },
  'k.name': { en: 'Name', ru: 'Имя' },
  'k.priority': { en: 'Load priority', ru: 'Приоритет загрузки' },
  'k.priorityHelp': { en: 'Higher loads earlier.', ru: 'Больше — грузится раньше.' },
  'k.disabled': { en: 'Disabled', ru: 'Отключён' },
  'k.requires': { en: 'Requires modules', ru: 'Нужны модули' },
  'k.hashInclude': { en: 'Integrity list: include', ru: 'Перечень целостности: включить' },
  'k.hashExclude': { en: 'Integrity list: exclude', ru: 'Перечень целостности: исключить' },
  'k.toolTimeouts': { en: 'Tool timeouts', ru: 'Таймауты тулов' },
  'k.toolTimeoutsHelp': { en: 'Tool = seconds. The module does not know about these.', ru: 'Тул = секунды. Модуль о них не знает.' },
  // форма
  general: { en: 'General', ru: 'Общее' },
  more: { en: 'More', ru: 'Ещё' },
  reset: { en: 'Reset to default', ru: 'Вернуть умолчание' },
  resetTo: { en: 'Default: {value}', ru: 'По умолчанию: {value}' },
  changed: { en: 'Changed from the default', ru: 'Изменено относительно умолчания' },
  absent: { en: 'Not in the file — the default applies', ru: 'В файле нет — действует умолчание' },
  noMarkup: { en: 'This file has no markup: captions are key names.', ru: 'В файле нет разметки: подписи — имена ключей.' },
  markupError: { en: 'Markup error in line {line}: {message}', ru: 'Ошибка разметки в строке {line}: {message}' },
  parseError: { en: 'The file has an error in line {line}: {message}. The form cannot be shown — fix it in the text.', ru: 'В файле ошибка в строке {line}: {message}. Форму не показать — поправьте в тексте.' },
  toText: { en: 'Open as text', ru: 'Открыть текстом' },
  readonly: { en: 'Read-only', ru: 'Только чтение' },
  // значения
  'bad.number': { en: 'Not a number', ru: 'Не число' },
  'bad.int': { en: 'Whole number expected', ru: 'Нужно целое число' },
  'bad.min': { en: 'Not less than {min}', ru: 'Не меньше {min}' },
  'bad.max': { en: 'Not more than {max}', ru: 'Не больше {max}' },
  'bad.size': { en: 'Size: e.g. 128 MB, 1.5 GB', ru: 'Размер: например, 128 МБ, 1,5 ГБ' },
  'bad.duration': { en: 'Duration: e.g. 90 s, 1.5 h, 500 ms', ru: 'Длительность: например, 90 с, 1,5 ч, 500 мс' },
  'bad.pattern': { en: 'Does not match the format', ru: 'Не подходит по формату' },
  'bad.color': { en: 'Color: #RRGGBB', ru: 'Цвет: #RRGGBB' },
  'bad.name': { en: 'Name is empty or taken', ru: 'Имя пустое или занято' },
  'bad.unique': { en: '«{value}» is already used', ru: '«{value}» уже есть' },
  // сущности
  add: { en: 'Add {item}', ru: 'Добавить: {item}' },
  addPlain: { en: 'Add', ru: 'Добавить' },
  remove: { en: 'Remove', ru: 'Удалить' },
  duplicate: { en: 'Duplicate', ru: 'Дублировать' },
  rename: { en: 'Rename', ru: 'Переименовать' },
  advancedFields: { en: 'Advanced settings', ru: 'Дополнительные настройки' },
  entryActions: { en: 'Entry actions', ru: 'Действия с карточкой' },
  selectType: { en: 'Choose a type', ru: 'Выберите тип' },
  customType: { en: 'Custom settings', ru: 'Свои параметры' },
  makeDefault: { en: 'Use as default', ru: 'Использовать по умолчанию' },
  emptyName: { en: 'Enter a name.', ru: 'Введите имя.' },
  takenName: { en: 'This name is already in use.', ru: 'Это имя уже занято.' },
  newName: { en: 'Name', ru: 'Имя' },
  empty: { en: 'Nothing here yet', ru: 'Пока пусто' },
  catalogUnavailable: { en: 'The settings catalog is currently unavailable.', ru: 'Каталог настроек пока недоступен.' },
  insertPreset: { en: 'Insert template', ru: 'Вставить шаблон' },
  // секрет
  saveBeforeSecret: { en: 'Save this entry before setting its secret.', ru: 'Сохраните карточку, затем задайте секрет.' },
  secretSet: { en: 'set', ru: 'задан' },
  secretEmpty: { en: 'not set', ru: 'не задан' },
  secretWithCard: { ru: 'Сохранить карточку и ключ', en: 'Save connection and API key' },
  secretWithCardHint: { ru: 'Enter сохранит новую карточку и запишет ключ в защищённое хранилище.', en: 'Enter saves the new connection and writes the key to protected storage.' },
  cardSaveFailed: { ru: 'Карточка не сохранена. Проверьте поля и повторите ввод.', en: 'Could not save the connection. Check its fields and try again.' },
  secretWrite: { en: 'Save secret', ru: 'Записать' },
  secretCancel: { en: 'Cancel', ru: 'Отмена' },
  secretHint: { en: 'Press Enter or the save button.', ru: 'Нажмите Enter или кнопку записи.' },
  secretWriting: { en: 'Saving…', ru: 'Идёт запись…' },
  secretRetry: { en: 'Write unconfirmed. Check the message above.', ru: 'Запись не подтверждена. Подробности в сообщении сверху.' },
  secretOwnerChanged: { en: 'Entry changed. Enter the secret again.', ru: 'Карточка изменилась. Введите секрет заново.' },
  secretDiscard: { en: 'Close and discard unsubmitted changes?', ru: 'Закрыть вкладку и отбросить неподтверждённые изменения?' },
  refNone: { en: 'Not selected', ru: 'Не выбран' },
  refClear: { en: 'Clear selection', ru: 'Сбросить выбор' },
  refMissing: { en: '{name} (entry missing)', ru: '{name} (карточка отсутствует)' },
  secretReplace: { en: 'Replace', ru: 'Заменить' },
  secretClear: { en: 'Clear', ru: 'Очистить' },
  activityShow: { en: 'Show', ru: 'Показать' },
  activitySettings: { en: 'Settings…', ru: 'Настройки…' },
  activityNone: { en: 'none', ru: 'нет' },
  secretNote: { en: 'The value is never shown.', ru: 'Значение не показывается никогда.' },
  // сводка
  changes: { en: 'Changes ({n})', ru: 'Изменения ({n})' },
  changesTitle: { en: 'Changed since the last save', ru: 'Изменено с последнего сохранения' },
  changeRevert: { en: 'Click to undo this change', ru: 'Нажмите, чтобы отменить изменение' },
  changesHint: { en: 'What will change in the file when saved', ru: 'Что поменяется в файле при сохранении' },
  // путь
  pick: { en: 'Choose…', ru: 'Выбрать…' },
  pickThis: { en: 'This folder', ru: 'Эта папка' },
  pickUp: { en: '.. (up)', ru: '.. (выше)' },
  pickRoots: { en: 'Folders', ru: 'Папки' },
  // список
  listAdd: { en: 'Add', ru: 'Добавить' },
  // единицы (units.js)
  'u.B': { en: 'B', ru: 'Б' }, 'u.KB': { en: 'KB', ru: 'КБ' }, 'u.MB': { en: 'MB', ru: 'МБ' }, 'u.GB': { en: 'GB', ru: 'ГБ' }, 'u.TB': { en: 'TB', ru: 'ТБ' },
  'u.ms': { en: 'ms', ru: 'мс' }, 'u.s': { en: 's', ru: 'с' }, 'u.min': { en: 'min', ru: 'мин' }, 'u.h': { en: 'h', ru: 'ч' }, 'u.d': { en: 'd', ru: 'д' },
  // поиск
  search: { en: 'Find a setting', ru: 'Найти настройку' },
  searchNone: { en: 'Nothing found', ru: 'Ничего не найдено' },
  // ошибки разбора TOML (toml-cst.js, коды)
  'toml.control': { en: 'control character', ru: 'управляющий символ' },
  'toml.extra': { en: 'extra text after the value', ru: 'лишнее после значения' },
  'toml.unclosed_string': { en: 'the string is not closed', ru: 'строка не закрыта' },
  'toml.bad_escape': { en: 'bad escape sequence', ru: 'плохая escape-последовательность' },
  'toml.bad_key': { en: 'bad key', ru: 'плохой ключ' },
  'toml.expected_key': { en: 'a key was expected', ru: 'ожидался ключ' },
  'toml.expected_value': { en: 'a value was expected', ru: 'ожидалось значение' },
  'toml.bad_date': { en: 'no such date or time «{value}»', ru: 'нет такой даты или времени «{value}»' },
  'toml.bad_value': { en: 'unknown value «{value}»', ru: 'непонятное значение «{value}»' },
  'toml.array_sep': { en: '«,» or «]» expected in the array', ru: 'в массиве ожидалась «,» или «]»' },
  'toml.table_sep': { en: '«,» or «}» expected in the table', ru: 'в таблице ожидалась «,» или «}»' },
  'toml.expected_eq': { en: '«=» expected', ru: 'ожидалось «=»' },
  'toml.expected_table_close': { en: '«]» expected', ru: 'ожидалось «]»' },
  'toml.expected_aot_close': { en: '«]]» expected', ru: 'ожидалось «]]»' },
  'toml.duplicate': { en: '«{name}» is already defined', ru: '«{name}» уже задан' },
  'toml.closed_table': { en: 'the table «{name}» cannot be extended here', ru: 'таблицу «{name}» здесь дополнить нельзя' },
  'toml.not_table': { en: '«{name}» is not a table', ru: '«{name}» — не таблица' },
  // окно настроек над копией настроек (канон v26.131): черновик, сохранение тулом write_settings, секрет — сразу
  notApplied: { en: 'Not saved: {text}', ru: 'Не записано: {text}' },
  secretFailed: { en: 'The secret was not written: {text}', ru: 'Секрет не записан: {text}' },
  readFailed: { en: 'Could not read the settings: {text}', ru: 'Не удалось прочитать настройки: {text}' },
  pendingRestart: { en: 'changed since the system started — some values take effect after a restart', ru: 'изменены после старта системы — часть значений вступит после перезапуска' },
  applyRestart: { en: 'takes effect after a restart', ru: 'вступит после перезапуска' },
  applyFixed: { en: 'fixed at start: takes effect after a restart', ru: 'задаётся при старте: вступит после перезапуска' },
  setChanged: { en: '{set}: entries changed', ru: '{set}: изменены записи' },
  'toml.markup_orphan': { en: 'the markup belongs to nothing (no key under it and no key = …)', ru: 'разметка ни к чему не относится (нет ключа под ней и нет key = …)' },
});

// ошибка разбора → текст на языке интерфейса
export function tomlMessage(err) {
  const key = settingsTexts['toml.' + err.code];
  return key ? t(key, err.params || {}) : String(err.message || err.code);
}
