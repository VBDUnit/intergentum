// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Раскладка записей канала «фронтенд ↔ бекенд» — по протоколу модуля gui (метки блока модуля 0x10000–0x10FFF;
// источник правды — modules/gui/server/channel.py). Как у записей кадра: первое поле — версия раскладки (1), имена
// полей — после неё, индекс = позиция + 1.

import { defineRecord as def } from '../frame/schema.js';

export const CMD = Object.freeze({
  // фронтенд → бекенд: намерение пользователя (intent — имя, args — словарь значений 078)
  COMMAND: def(0x10000, ['requestId', 'intent', 'args']),
  // бекенд → фронтенд: ответ на команду. status: done | accepted | refused | error; reason — код причины (или null),
  // text — необязательный текст на языке ядра (когда кода нет или он неизвестен фронтенду); value — что вернуло
  // намерение (словарь: id загрузки, ответ функции…) или null. accepted — команда-ТУЛ принята (канон, арх. gui,
  // «Команды»): тул вызван лентой GUI-активности, его итог придёт уведомлением command_result с тем же requestId
  REPLY: def(0x10001, ['requestId', 'status', 'reason', 'text', 'value']),
  // бекенд → фронтенд без запроса: уведомление модуля gui. Не кадр мира — в машину времени
  // не попадает. position — номер записи кольца потока (null — личное уведомление окна), kind — вид (NOTICE ниже),
  // value — словарь
  NOTICE: def(0x10011, ['position', 'kind', 'value']),
  // поток вниз: кадр мира (блок кадра 078 как есть) с позицией кольца; RESYNC — позиция ушла из кольца, нужен снимок;
  // SNAPSHOT — свежий I-кадр (ответ /api/snapshot) с позицией, с которой продолжать поток
  FRAME: def(0x10010, ['position', 'frame']),
  RESYNC: def(0x10012, ['position']),
  SNAPSHOT: def(0x10013, ['position', 'frame']),
  // пульс: вырожденный кадр контекста с номером number — «ничего не изменилось»; номер кадра контекста ядро сдвигает
  // и на пустом P (база следующего P — номер последнего пустого). Голый пульс (вырожденный блок) — без номера
  PULSE_FRAME: def(0x10014, ['number']),
});

// Виды уведомлений (ВРЕМЕННЫЕ имена — пока модуль gui не определил свои):
export const NOTICE = Object.freeze({
  // возможности этой GUI-активности: { draw_links, erase_links, cancel_waits: bool, note_one, note_two, empty_task: bool }
  //   — в уведомлении только изменившиеся ключи. empty_task — «Создать агента» без задачи можно (живых агентов в зоне GUI
  //   не больше настройки [create_agent].empty_max), иначе create_agent откажет task_required.
  //   draw_links / erase_links / cancel_waits — есть ли право на graph_add_edge / graph_remove_edge / cancel_wait;
  //   note_one / note_two — текст описания связи по умолчанию (односторонней / двусторонней): { язык: шаблон } на всех
  //   обязательных языках — текст пишет человек, поле показывает шаблон на языке интерфейса. Места {to}, {to:dat},
  //   {from}, {a}, {b} — id агентов; фронтенд подставляет «вид + id» в нужном падеже (links/names.js)
  CAPS: 'caps',
  GRANTS_CHANGED: 'grants_changed',   // { activity } — права активности изменились (событие ролей): переспросить
  // { request, status: done | refused | error, reason, text, value } — итог команды-тула (ответ тула из ленты GUI)
  COMMAND_RESULT: 'command_result',
  PULSE: 'pulse',       // { from, to, tool } — отправлено сообщение (импульс по линии)
  WAIT: 'wait',         // { tool, from, target, on } — ожидание началось (on) / закончилось
  WAITS: 'waits',       // { list: [{ tool, from, target }] } — все текущие ожидания (подключение, переподключение)
  TABS_CHANGED: 'tabs_changed',   // {} — модуль подгрузили: вкладки настроек активности переспросить (activity_tabs)
  // { activity, module, items: { id: { visible, enabled, note } } | tree: [пункты] | error: 'no_function' | 'failed' |
  //   'timeout', text? } — ответ модуля о своих пунктах меню активности
  MENU_STATE: 'menu_state',
  // личное: ответ модуля о пунктах меню записи дерева файлов { entry, module, items | tree | error } — как menu_state
  FILES_MENU_STATE: 'files_menu_state',
  // { agent_size: [w, h], tool_size: [w, h], nav_hint, link_len_mul } — размеры при рождении и настройки холста.
  // Приходит при подключении и после правки настроек. Отсутствующий ключ не меняет текущее значение.
  LOOK: 'look',
  MENU_GROUPS_CHANGED: 'menu_groups_changed',   // {} — модуль подгрузили / выгрузили: переспросить activity_menu_groups
  // Палитры: {} — набор палитр изменился (переспросить palette_list);
  // { module, palette } — элементы палитры изменились (переспросить palette_items)
  PALETTES_CHANGED: 'palettes_changed',
  PALETTE_ITEMS_CHANGED: 'palette_items_changed',
  SETTINGS_CHANGED: 'settings_changed',
  MESSAGE_EDITOR_RICH: 'message_editor_rich',
  // Вкладки модулей (.gui/custom_tabs/<имя>/): { tabs: [{ id, module, tab, title, help, icon, icon_type, order, color,
  //   native }] } — реестр целиком (первый раз — в hello, поле custom_tabs); title, help — банками языков
  CUSTOM_TABS: 'custom_tabs',
  // личное: модуль пультом открыл свою вкладку в этом окне { id, data } (id вкладки — «модуль.вкладка»; data — значение
  // модуля как есть, вкладка получит его событием 'open')
  CUSTOM_TAB_OPEN: 'custom_tab_open',
  // личное: окно показывает мир модуля вместо живого { module, source, position, banner, button, check_s } или null —
  // снова живой (первый раз — в hello, поле world_view); banner, button — тексты модуля (строка или банк языков)
  WORLD_VIEW: 'world_view',
});

export const STATUS = Object.freeze({ DONE: 'done', ACCEPTED: 'accepted', REFUSED: 'refused', ERROR: 'error' });

// Намерения — имена (канон, арх. gui). Команды-ТУЛЫ (мутируют мир от имени человека или читают файлы — тулом лентой
// GUI-активности) отвечают accepted, итог — command_result; остальные — функции, ответ сразу (done). Какие — TOOL_INTENTS.
export const INTENT = Object.freeze({
  // args: { language: 'ru' | 'en' | 'auto' } — язык ядра на следующий старт (тул change_language модуля базовых тулов)
  CHANGE_LANGUAGE: 'change_language',
  // args: { provider: имя } — провайдер инференса по умолчанию (настройка ядра default_inference_provider; ВРЕМЕННОЕ имя
  // — пока модуль gui не определил своё). Тул лентой GUI-активности
  // (write_settings). Отказ: no_provider — такого провайдера нет. Сейчас какой и какие есть — состояние модуля gui:
  // inference_provider (имя | '' — не выбран), inference_providers ([{ name, family }])
  SET_DEFAULT_PROVIDER: 'set_default_provider',
  // args: { activity: id, chunks: [{ kind: 'text', text } | вложение] } — сообщение человека в ленту активности. Автор —
  // тул gui, бекенд помечает сообщение метой «от куратора»
  SEND_MESSAGE: 'send_message',
  // Правка и удаление сообщения ленты (решение владельца 12.11; бекенд — server/edits.py): тул edit_message(_interroom)
  // / delete_message(_interroom) лентой GUI-активности.
  //   edit_message   { activity, message, count, chunks } — chunks: все чанки нового содержимого по порядку:
  //     { kind: 'text', text, from? } (from — номер исходного чанка, чью мету текст наследует) |
  //     { kind: 'chunk', index, id? } (исходный чанк как есть) | { kind: 'upload', upload } (новое вложение);
  //     count — сколько чанков у сообщения видело окно (сверка «сообщение то же»)
  //   delete_message { activity, message }
  //   Отказы: message_gone, message_changed, edit_refused (тул отказал — text его ответа)
  EDIT_MESSAGE: 'edit_message',
  // Кнопка «Стоп» поля ввода ленты агента (решение владельца 12.11; server/stop.py): остановить генерацию агента в любой
  // фазе — публичная inference_abort_generation. stop_generation { activity } → value: { stopped } (false — генерации
  // уже нет). Нет модуля инференса — отказ no_function.
  STOP_GENERATION: 'stop_generation',
  CLOCK_SAMPLE: 'clock_sample',
  DELETE_MESSAGE: 'delete_message',
  // args: { task: строка, chunks?: [вложения] } — новый агент от GUI с задачей первым сообщением (плашка GUI-ноды)
  // → value: { activity: id }. Задача пустая и вложений нет — модуль gui пишет первое сообщение сам: шаблон настройки
  // [create_agent].empty_task рендером ядра; шаблон битый — отказ bad_empty_task и WARNING gui.empty_task_invalid
  CREATE_AGENT: 'create_agent',
  // «Написать всем». Кому может писать активность from — по правам на ВСЕ тулы отправки
  // (send_message, родителю / потомку, межкомнатные); считает модуль gui через модуль распознавания:
  //   message_reach { from } → value: { targets: [id агентов] }; переспросить — по уведомлению grants_changed { activity: from }
  //   message_all { targets, chunks } → value: { sent: [id], refused: { id: причина } }; тул отправки каждому выбирает
  //     бекенд и каждого перепроверяет
  MESSAGE_REACH: 'message_reach',
  MESSAGE_ALL: 'message_all',
  // Мешок загрузок: вложение из поля ввода грузится до отправки сообщения.
  //   upload_start   { name, hint, size }        → value: { upload: id } (размер больше предела — отказ сразу)
  //   upload_part    { upload, offset, bytes }   — часть байтов по порядку
  //   upload_discard { upload }                  — убрали из поля / отмена
  // В send_message и create_agent вложение — чанк { kind: 'upload', upload: id, name, hint }; бекенд дожидается
  // конца загрузки сам; нет такой загрузки — отказ upload_missing.
  UPLOAD_START: 'upload_start',
  UPLOAD_PART: 'upload_part',
  UPLOAD_DISCARD: 'upload_discard',
  // Связи. Кто кому может писать — вычисляет бекенд функциями распознавателя:
  //   message_targets { activities: [id] } → value: { rights: { id: { any, targets: [id], cross_any, cross: [id], except: [id] } } }
  //     except — «кому угодно, кроме этих» (связь с агентом «кому угодно» стёрли)
  //     any / targets — тул send_message (своя комната), cross_any / cross — межкомнатный interroom_send_message
  // Человек натянул стрелку — намерение, не права (2.6, К-11); бекенд зовёт graph_add_edge с direction и пишет обоим
  // агентам (2.7):
  //   link_add { from, to, direction: 'forward' | 'both', note } → value: { added: ['X>Y'…] } (пусто — уже было)
  MESSAGE_TARGETS: 'message_targets',
  LINK_ADD: 'link_add',
  // Стёрка: связь — целиком (оба направления), бекенд зовёт graph_remove_edge (direction = both) и
  // пишет обоим агентам; ожидание — бекенд зовёт тул отмены ожидания (cancel_wait), тул ожидания прерывается сам (К-12):
  //   link_remove { from, to } → value: { removed: ['X>Y'…] } (пусто — связи не было)
  //   wait_cancel { tool }     → принято / отказ not_waiting
  LINK_REMOVE: 'link_remove',
  WAIT_CANCEL: 'wait_cancel',
  // С кем GUI-активность вообще может это делать. Цели: { any: true } — с кем угодно |
  // { activities: [id] } — только с этими.
  //   link_targets { mode: 'two' }   → value: { links: Цели }              — двусторонняя: раз при входе в режим; связь
  //                                                                          X–Y можно, если в списке оба
  //   link_targets { mode: 'erase' } → value: { links: Цели, waits: Цели } — стёрка: раз при входе; ожидание — если в
  //                                                                          списке тул ожидания
  //   Односторонняя — «к кому от X» в начале каждой протяжки от X (Д-24); тянуть можно от любого агента:
  //   link_targets { mode: 'one', from: X }  → value: { links: Цели }
  // Дерево файлов: иерархия едет в кадрах (состояние модуля files), живая навигация уточняет
  // её здесь. Запись — [id, родитель, вид, имя, размер, создан, изменён, флаги], как в кадре, но имя целиком.
  //   fs_list { id }                    → value: { entries: [запись…], total } — полное содержимое папки / корня
  //   fs_read { id, offset?, limit? }   → value: { size, hint, bytes } — кусок файла (предел куска — у бекенда)
  //   отказы: not_found · not_dir · not_file · denied (акт отказал: ссылки и т. п.) · too_large
  // Текстовые файлы для редактора. Кодировку разбирает
  // бекенд: фронтенд получает и отдаёт текст. expect — отпечаток «каким файл был» (непрозрачная строка бекенда).
  //   fs_read_text  { id, limit }               → value: { text, encoding, newline, bom, mtime, size, expect, truncated }
  //   fs_write_text { id, text | upload, expect } → value: { mtime, size, expect }
  //   отказы чтения: not_found · not_file · not_text · denied; записи: changed (value: { mtime, size, expect } — файл
  //   уже другой, ничего не записано) · no_right · too_large · not_found · upload_missing
  FS_LIST: 'fs_list',
  FS_READ: 'fs_read',
  FS_READ_TEXT: 'fs_read_text',
  FS_WRITE_TEXT: 'fs_write_text',
  // Файл — просмотрщику модуля (решение владельца 03.11; сервер — view_sources.py): знак источника на сессию окна.
  //   view_file_open  { id }      → value: { source, viewer: запись реестра | null, type, size }   (команда-тул)
  //   view_file_close { source }  → {} — просмотр закрыт, файл отпущен
  //   отказы открытия: not_found · not_file · refused (текст тула) · denied
  VIEW_FILE_OPEN: 'view_file_open',
  VIEW_FILE_CLOSE: 'view_file_close',
  // Файлы настроек ядра и модулей — корень «Настройки» дерева
  // файлов. Файловым тулам они закрыты (канон; на fs_* — отказ settings_file): читаются и пишутся тулами настроек
  // текстом целиком, теми же аргументами и ответами, что fs_read_text / fs_write_text (владелец 16.10.2026, К-Н1):
  //   read_settings  { target, limit }                  → value: как у fs_read_text (+ pending — ждёт перезапуска)
  //   write_settings { target, text | upload, expect }  → value: как у fs_write_text; отказы — те же
  //   target — id файла из settings_list.
  //   settings_list {} → value: { root: { id, kind: 's', name }, files: [{ id, parent, kind, name, size, ctime, mtime,
  //     flags, role: { kind: 'settings', of: 'kernel' | 'module', name }, title: { ru, en }, path, pending, access }] }
  //   pending — файл изменён после старта системы (вступит после перезапуска); access — есть ли право на чтение
  SETTINGS_LIST: 'settings_list',
  READ_SETTINGS: 'read_settings',
  WRITE_SETTINGS: 'write_settings',
  WRITE_SECRET_SETTING: 'write_secret_setting',
  // Настройки активности — вкладки от модулей. Шаблон вкладки лежит у модуля
  // (.gui/activity_settings/<вкладка>.toml), значения хранит и правит модуль своими функциями; модуль gui проверяет зону
  // и рубильник оператора и зовёт их. language — язык интерфейса (тексты ошибок и пояснений модуля).
  //   activity_tabs {} → value: { tabs: [{ module, tab, title: { язык: текст }, for, tools, order, template }] }
  //   activity_settings_get { activity, module, tab, language } → value: { settings: { ключ: Setting } }
  //   activity_settings_set { activity, module, tab, changes, reset, language } → value: { result: { ключ: null | текст } }
  //   Setting — { value, readonly?, note?, options?: [{ value, label }], source?: 'own' | 'base', base? }
  //   отказы: no_function · failed (text) · out_of_zone · floor_off · no_tab · activity_gone
  ACTIVITY_TABS: 'activity_tabs',
  ACTIVITY_SETTINGS_GET: 'activity_settings_get',
  ACTIVITY_SETTING_GET: 'activity_setting_get',
  ACTIVITY_SETTINGS_SET: 'activity_settings_set',
  // Пункты меню активности от модулей. Группы — из .gui/activity_menu/<группа>.toml модулей.
  //   activity_menu_groups {} → value: { groups: [{ module, group, order, items }] }
  //   activity_menu_state { activity, modules: [{ module, items: [id] }], language } → принято сразу; ответы модулей —
  //     уведомлениями menu_state по мере готовности
  //   activity_menu_click { activity, module, item, language } → value: { error: null | текст } (пункт с tool — вызов тула
  //     лентой GUI, иначе функция модуля)
  //   отказы: out_of_zone · activity_gone · no_function
  ACTIVITY_MENU_GROUPS: 'activity_menu_groups',
  ACTIVITY_MENU_STATE: 'activity_menu_state',
  ACTIVITY_MENU_CLICK: 'activity_menu_click',
  // Меню записи дерева файлов (решение владельца 30.10; бекенд — server/files_menu.py): как меню активности, цель —
  // запись дерева { id, kind, name, sealed, cut, names }; группы — .gui/files_menu/ модулей
  //   files_menu_groups {} → value: { groups }; files_menu_state { …запись, modules } → {} (ответы — files_menu_state);
  //   files_menu_click { …запись, module, item } → value: { error }
  //   fs_path { id } → value: { path } — путь, как его принимают тулы модуля файлов; отказ not_found
  //   fs_reveal { id } → value: {} — показать в проводнике машины бекенда; отказы unavailable · not_found ·
  //     not_local_file · failed (виден, только если в hello files_reveal)
  FILES_MENU_GROUPS: 'files_menu_groups',
  FILES_MENU_STATE: 'files_menu_state',
  FILES_MENU_CLICK: 'files_menu_click',
  FS_PATH: 'fs_path',
  FS_REVEAL: 'fs_reveal',
  LINK_TARGETS: 'link_targets',
  // Палитры модулей. Кнопка — .gui/palettes/<палитра>.toml модуля (id палитры — имя файла);
  // содержимое и реакция — функции модуля gui_palette_items / gui_palette_targets / gui_palette_drop.
  //   palette_list { language } → value: { palettes: [{ module, palette, title, help, hint, icon, icon_type, order, color }] }
  //     title, help, hint — на языке окна; icon — байты файла значка, icon_type — его тип; color — цвет элементов
  //   palette_items { module, palette, language } → value: { items: [{ id, title, text, icon?, color? }] } (color — свой у элемента)
  //   palette_targets { module, palette, item, candidates: [id активности] } → value: { allow: [id] } (только из candidates)
  //   palette_drop { module, palette, item, activity, language } — ТУЛ: модуль отвечает списком вызовов, модуль gui
  //     печатает их лентой GUI-активности по очереди; итог — command_result: done / refused (reason: already — тул
  //     ничего не сделал, уже было; no_target; no_item; …)
  //   отказы: no_palette · no_function · out_of_zone · activity_gone
  PALETTE_LIST: 'palette_list',
  PALETTE_ITEMS: 'palette_items',
  PALETTE_TARGETS: 'palette_targets',
  PALETTE_DROP: 'palette_drop',
  // О модулях: рассказы (.gui/about.toml) и строки субтитров режиссёра (.gui/subtitles/) — канон v26.103.
  //   about { language } → value: { modules: [{ module, title, summary, lines: [{ ru, en, when? }] }] }
  //     title, summary — на языке окна; строка субтитров — на всех языках; when — условие кадра (нет — всегда)
  ABOUT: 'about',
  // Вкладки модулей: действие человека на вкладке → публичная функция модуля gui_custom_tab_call с пультом.
  //   custom_tab_call { module, tab, op, args, language } → value: { value } — ответ модуля как есть
  //   отказы: no_tab · no_function · failed (функция упала; text — причина) · bad_command (op — не строка)
  CUSTOM_TAB_CALL: 'custom_tab_call',
  // Файл из вкладки (письмо рекордера 02.11): как custom_tab_call, но ответ модуля — {download: {ref, name, size, type}}
  //   custom_tab_download { module, tab, op, args, language } → value: { url, name, size } — одноразовая ссылка
  //   (GET url?token=… — поток байтов с Content-Disposition: attachment); отказы — как у custom_tab_call
  CUSTOM_TAB_DOWNLOAD: 'custom_tab_download',
  // События вкладки модуля → модулю служебным op gui.<событие> (решение владельца 30.10)
  //   custom_tab_event { module, tab, event: opened | closed | shown | hidden } → value: {}
  CUSTOM_TAB_EVENT: 'custom_tab_event',
  // Окно закрывает страницу — модулям, которых оно касалось, gui.window_gone сразу (не дожидаясь срока)
  BYE: 'bye',
  // Мир модуля в окне (уведомление world_view): кадры у модуля через gui и возврат к живому миру
  //   world_view_frames { fresh } → value: { reset, frames: [байты кадров], more, position } | { gone: true }
  //   world_view_leave {} → value: {}
  //   отказы: no_world_view · no_function · failed
  WORLD_VIEW_FRAMES: 'world_view_frames',
  WORLD_VIEW_LEAVE: 'world_view_leave',
  // Пауза мира (арх gui §8б: прямые ядерные, работают и на паузе); флаг паузы окно видит в кадрах — kernel_pause
  //   world_pause {} → value: { paused: true }   world_resume {} → value: { paused: false }
  // Названия ролей на языках — подпись пачки роли в ленте (views/feed/role-titles.js)
  //   role_titles {} → value: { titles: { имя роли: { язык: название } } }
  ROLE_TITLES: 'role_titles',
  WORLD_PAUSE: 'world_pause',
  WORLD_RESUME: 'world_resume',
  // Щелчок по записи дерева файлов (модуль файлов) → модулям, подписанным на щелчки (.gui/files_tree.toml), их функция
  // gui_files_tree_click с пультом (решение владельца 30.10). Своё действие окно делает само, ответа не ждёт.
  //   files_tree_click { id, click: click | double } → value: {}
  FILES_TREE_CLICK: 'files_tree_click',
});

// Команды-тулы: ответ accepted, итог — уведомлением command_result (канон: все файловые операции, создание агента,
// сообщения, связи, язык — тулы лентой GUI-активности).
export const TOOL_INTENTS = new Set([
  INTENT.CHANGE_LANGUAGE, INTENT.SET_DEFAULT_PROVIDER, INTENT.SEND_MESSAGE, INTENT.EDIT_MESSAGE, INTENT.DELETE_MESSAGE,
  INTENT.CREATE_AGENT, INTENT.MESSAGE_ALL, INTENT.LINK_ADD, INTENT.LINK_REMOVE,
  INTENT.WAIT_CANCEL, INTENT.FS_LIST, INTENT.FS_READ, INTENT.FS_READ_TEXT, INTENT.FS_WRITE_TEXT,
  INTENT.READ_SETTINGS, INTENT.WRITE_SETTINGS, INTENT.WRITE_SECRET_SETTING, INTENT.PALETTE_DROP,
]);
