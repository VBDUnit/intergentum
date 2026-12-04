<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# Приложение к ТЗ модуля gui: протокол канала «браузер ↔ бекенд»

> Редакция 1 (23.10.2026). Схема записей — у модуля gui (арх gui, справочный блок «Канал фронтенд ↔ бекенд»); метки —
> блок модуля `0x10000–0x10FFF` (арх 078 §3, v26.72). Записи — `Record(метка, поля)` базового слоя 078; первое поле
> каждой записи — версия раскладки (сейчас `1`). Меняется состав полей — новая версия записи, не тихий сдвиг.

## 1. Общее

- Всё, что ходит между браузером и бекендом, — блоки 078. Один блок — одна запись протокола (кроме пульса).
- Кадры снимков едут **как есть**: байты блока кадра (`Frame.bytes`) — полем записи `FRAME` / `SNAPSHOT`, без
  перекладки. Байты ≥ 64 КиБ писатель 078 кладёт сегментом без копии.
- Строки — UTF-8; идентификаторы — строками (как в кадрах); словари — с ключами-строками.
- Токен — заголовок `X-Token` (или `?token=`); сессия — `?session=` у потоковых маршрутов, заголовок `X-Session` у
  команд.

## 2. Метки

| метка | запись | поля после версии | кто шлёт |
|---|---|---|---|
| `0x10000` | `COMMAND` | `request_id` (int, уникален в сессии), `intent` (str), `args` (dict) | браузер |
| `0x10001` | `REPLY` | `request_id`, `status` (`done`/`accepted`/`refused`/`error`), `reason` (str \| None — код), `text` (str \| None — на языке окна, если кода мало), `value` (dict \| None) | бекенд |
| `0x10010` | `FRAME` | `position` (int), `frame` (bytes — блок кадра 078) | бекенд, поток |
| `0x10011` | `NOTICE` | `position` (int \| None — None у личных уведомлений сессии), `kind` (str), `value` (dict) | бекенд, поток |
| `0x10012` | `RESYNC` | `position` (int — текущая позиция бекенда) | бекенд, поток |
| `0x10013` | `SNAPSHOT` | `position` (int), `frame` (bytes — I-кадр) | бекенд, ответ `/api/snapshot` |
| `0x10014` | `PULSE_FRAME` | `number` — номер вырожденного кадра контекста: «связь жива, мир не изменился». Ядро сдвигает номер кадра и на пустом P, база следующего P — этот номер; окно ставит его себе (пульсы, пришедшие, пока окно ждёт снимок, копит). Голый вырожденный блок 078 (`09 f8 2f 02`) окно понимает как «номер +1» (так идут пустые кадры записи) | бекенд, поток |
| `0x10100` | `VIEWER_CALL` | `request_id` (int), источник (str — id бинарного чанка из кадров или знак файла `file_…` из `view_file_open`), `op` (str), `args` (dict; язык окна — `language`) | браузер, тело `POST /api/viewer/<id>/call` |
| `0x10101` | `VIEWER_RESULT` | `request_id`, `payload` (dict — структура бекенд-части) | бекенд возвращает структуру с MIME-типом `application/vbdunit-intergentum-record`. Байты бекенд-части идут со своим MIME-типом |

Раскладка блока: `0x10000–0x100FF` — канал (выше); `0x10100–0x101FF` — просмотрщики (Э9); `0x10200–0x10FFF` — запас.

## 3. Поток вниз — `GET /api/stream?session=<id>&from=<позиция>`

Ответ `200`, `Content-Type: application/octet-stream`, `Cache-Control: no-store`, тело — блоки подряд, без конца (серия
`send` с `more=true`). Читатель режет поток по конверту 078 (магия, длина, свёртка); битый блок — ресинхронизация по
магии (`kernel_deserialize_stream_non_atomic` у Python, тот же читатель у фронтенда).

- **Позиция** — сквозной номер записей кольца бекенда (кадры и общие уведомления). Растёт на 1 с каждой такой записью.
  Пульс и личные уведомления позиции не двигают.
- **Без `from`** (новое подключение): первой записью — `NOTICE hello` (личное), дальше — живые записи. Фронтенд
  параллельно берёт `/api/snapshot` и применяет записи потока с позицией больше позиции снимка.
- **С `from=N`** (переподключение): `N` в кольце — сначала докат записей `N+1…`, потом живые; `N` старше кольца —
  `RESYNC`, фронтенд берёт снимок.
- **`session`** — id из `hello`; неизвестная сессия (бекенд перезапущен) — новая сессия и `hello`.

Каталог просмотра в `hello` включает `viewers` и `viewer_documents`. Второе поле отображает ID
просмотрщика в версию регистрации текущего процесса. Уведомление `viewers {types, documents}`
заменяет обе части каталога (§5а).

## 4. Команды — `POST /api/command`

Тело — блок с одной записью `COMMAND`; ответ `200` — блок с одной записью `REPLY`. Ошибки транспорта — коды HTTP (401,
413); ошибки команды — внутри `REPLY`.

- `done` — функция исполнена, `value` — результат.
- `accepted` — команда-тул принята: вызов напечатан лентой GUI-активности; итог — `NOTICE command_result` с тем же
  `request_id` в поток этой сессии. Сессия помнит последние 64 итога и повторяет их окну при каждом переподключении
  потока (итог мог уйти, пока потока не было); окно берёт итог по номеру один раз, повтор полученного — мимо.
  Переподключённому окну заново — и `world_view` (что оно показывает: мир модуля или `null`).
- `refused` — отказ по делу, `reason` — код (§7), `text` — по желанию.
- `error` — поломка: `reason` — `bad_command` (запись не разобралась) или `failed` (функция упала; текст без стека).

`clock_sample {}` возвращает `{local_ms}`. Сервер получает местное время актом `sys.time.local`
и кодирует его на условной шкале UTC, в миллисекундах. `look.clock` в `hello` и уведомлениях
`look` содержит `header`, `plate`, `format`, `flash`. Окно опрашивает сервер, пока видны часы.

`stop_generation {activity}` возвращает `{stopped}`. В окне, показывающем мир модуля, включая архив,
команда отклоняется с причиной `world_view`.

## 5. Намерения

Класс: **Ф** — функция (ответ сразу), **Т** — команда-тул (`accepted` → `command_result`). Этап — по ТЗ §18.

| намерение | класс | аргументы | что делает бекенд | `value` | отказы | этап |
|---|---|---|---|---|---|---|
| `activity_tabs` | Ф | — | вкладки из реестра вкладов | `{tabs: [{module, tab, title, for, tools, order, template}]}` | — | Э4 |
| `activity_settings_get` | Ф | `activity, module, tab, language` | зона → процедура → `gui_activity_settings_get` | `{settings: {ключ: Setting}}` | `out_of_zone`, `activity_gone`, `no_tab`, `no_function`, `failed` | Э4 |
| `activity_settings_set` | Ф | `activity, module, tab, changes, reset, language` | зона, рубильник → `gui_activity_settings_set` | `{result: {ключ: None \| текст}}` | + `floor_off` | Э4 |
| `activity_menu_groups` | Ф | — | группы меню из реестра | `{groups: [{module, group, order, items}]}` | — | Э4 |
| `activity_menu_state` | Ф | `activity, modules: [{module, items}], language` | параллельно `gui_activity_menu_state`; ответы — `menu_state` | `{}` (принято) | `out_of_zone`, `activity_gone` | Э4 |
| `activity_menu_click` | Ф или Т | `activity, module, item, language` | пункт без `tool` — `gui_activity_menu_click` (Ф, `{error}`); с `tool` — вызов тула (Т) | `{error: None \| текст}` | `out_of_zone`, `activity_gone`, `no_function`, `floor_off` (для «Завершить немедленно») | Э4/Э5 |
| `palette_list` | Ф | `language` | палитры из реестра; `title`, `help`, `hint` — на языке окна (смена языка — переспросить); значок — байты файла `icon` с типом `icon_type` (`image/svg+xml` / `image/png`), нет файла — `None` | `{palettes: [{module, palette, title, help, hint, icon, icon_type, order, color}]}` | — | Э4 |
| `palette_items` | Ф | `module, palette, language` | `gui_palette_items`; ответ модуля — как есть: `title`, `text` строкой или банком языков (выбирает фронтенд) | `{items: [{id, title, text, icon?, color?}]}` | `no_palette`, `no_function` | Э4 |
| `palette_targets` | Ф | `module, palette, item, candidates` | `gui_palette_targets` (кандидаты — в зоне) | `{allow: [id]}` | `no_palette`, `no_function` | Э4 |
| `palette_drop` | Т | `module, palette, item, activity, language` | `gui_palette_drop` → цепочка `calls` | итог цепочки | `no_target`, `already`, `denied`, … | Э5 |
| `send_message` | Т | `activity, chunks: ({kind:'text', text} \| {kind:'upload', upload})` | `send_message` / `send_message_interroom` (§9.4 ТЗ), вложения за текстом | — | `empty_message`, `activity_gone`, `out_of_zone`, `upload_missing`, `upload_incomplete`, `denied` | Э5, вложения — Э6 |
| `create_agent` | Т | `task, chunks?` | тул `create_agent` модуля ролей с ролью `[create_agent].role` (консьерж); пустая задача — задачей идёт отрендеренный шаблон `[create_agent].empty_task` (один вызов: `task` у `create_agent` обязателен); вложения `chunks` (только `{kind:'upload'}`) — аргументом `attachments` | `{activity: id}` | `task_required`, `bad_empty_task`, `upload_missing`, `denied`, `unrecognized` | Э5 |
| `change_language` | Т | `language` | тул `change_language`; после итога — `system` всем | — | `language_unsupported`, `denied` | Э5 |
| `wait_cancel` | Т | `tool` | тул `cancel_wait(target_activity_id=tool)` | — | `not_waiting`, `denied` | Э5 |
| `message_targets` | Ф | `activities` | `recognizer_tool_targets` по тулам смысла `message` с адресатом в аргументе; кандидаты — жители зоны | `{rights: {id: {targets, cross}}}` (`targets` — своя комната, `cross` — другие комнаты зоны; `any` снят каноном v26.62) | `out_of_zone`, `activity_gone` | Э7 |
| `message_reach` | Ф | `from` | то же, объединение | `{targets: [id]}` | `out_of_zone`, `activity_gone` | Э7 |
| `message_all` | Т | `targets, chunks` | каждому — свой тул отправки (§9.4 ТЗ), вызовы параллельно, каждого перепроверяет распознаватель | `{sent: [id], refused: {id: причина}}` | `empty_message`, `no_target` | Э7 |
| `upload_start` | Ф | `name, hint, size` | мешок | `{upload: id}` | `upload_too_large` (текст `window` — превышен предел окна), `bad_command` | Э6 |
| `upload_part` | Ф | `upload, offset, bytes` | мешок | `{}` | `upload_missing`, `upload_offset` (текст — сколько уже принято), `upload_too_large` (больше объявленного — загрузка выброшена) | Э6 |
| `upload_discard` | Ф | `upload` | мешок | `{}` | — | Э6 |
| `settings_list` | Ф | — | файлы настроек: ядро и загруженные модули; права GUI на тулы настроек | `{files: [{name, kind: kernel\|module, title?, pending, icon, icon_type}], read, write}` (`title` есть в каждой записи модуля и содержит словарь `{ru, en}` из `.gui/about.toml` или `null`. `name` используется как `target` в командах чтения и записи. `pending` — `None`: без чтения не известно; `icon` — байты иконки настроек модуля из `.gui/settings_icon.svg\|png`, `icon_type` — её тип; нет — `None`, окно рисует обычную шестерёнку; иконка показывается как есть, без перекраски) | — | Э8 |
| `read_settings` | Т | `target` | тул `read_settings(target, full = true)` (канон v26.133); YAML ответа разбирает бекенд | `{target, changed_since_start, header, sections: [{path, markup}], settings: [{key, path, markup, value, default, changed, apply?, secrets?, entity_write?} \| {key, path, markup, secret: true, secret_set}]}` — в порядке файла; `key` — как в ответе тула, `path` — части | `denied`, `bad_target`, `bad_settings` (ответ тула — не копия: отказ тула, текст в `text`) | Э8 |
| `write_settings` | Т | `target, changes: [[key, value \| null]]` | тул `write_settings(target, changes)` YAML-словарём; применилось ли — перечитыванием тулом чтения | `{settings}` — свежие настройки той же формы, что у `read_settings`; `text` — ответ тула | `denied`, `bad_target`, `bad_changes`, `not_applied` (тул не записал или записал не то — в `text` его ответ, в `value.settings` — свежие) | Э8 |
| `write_secret_setting` | Т | `target, field, value` | тул `write_secret_setting` (значение — секретным аргументом); `""` — стереть; проверка — перечитыванием | `{settings}` | `denied`, `bad_target`, `bad_changes`, `not_applied` | Э8 |
| `about` | Ф | `language` | рассказы модулей и строки субтитров из реестра вкладов; `title`, `summary` — на языке окна; строка субтитров — на всех языках с условием кадра (канон v26.103) | `{modules: [{module, title, summary, lines: [{ru, en, when?}]}]}` | — | Э4 |
| `announcements` | Ф | `language` | анонсы из реестра вкладов | `{lines: [...]}` | — | Э4 |
| `link_targets` | Ф | `mode: one \| two \| erase`, `from` (при `one`) | кандидаты — жители зоны; `recognizer_tool_targets` по тулам пары `graph_add_edge[_interroom]` (своя комната / между комнатами; при `one` — с известным `from_activity_id`), при `one` — ещё `roles_check_extend_tool_argument_limit` на тул отправки; `erase` — по `graph_remove_edge[_interroom]` и цели `cancel_wait` | `{links: {activities: [id]}}`, при `erase` — ещё `waits: {activities: [id]}` | `bad_command`, `out_of_zone` | — |
| `link_add` | Т | `from, to, direction: forward \| both, note` | X уже пишет Y (`recognizer_check_tool_call` на тул отправки) — ничего не зовёт; иначе один вызов `graph_add_edge[_interroom]` с недостающим направлением и описанием (`note` или текст по умолчанию); после — письма обоим агентам тулом отправки окна, текст человека сверху | `{added: ['X>Y'…]}` (пусто — уже было) | `bad_pair`, `bad_command`, `activity_gone`, отказ тула — текст в `text` | — |
| `link_remove` | Т | `from, to` | что было — проверкой права на тул отправки в обе стороны; один вызов `graph_remove_edge[_interroom]` с `direction = both`; письма обоим | `{removed: ['X>Y'…]}` (пусто — связи не было) | `bad_pair`, `activity_gone`, отказ тула — текст в `text` | — |
| `fs_read_text` | Т | `id, limit` | путь — `get_tree_entry_path` модуля files; тул `read_file(path, max_len, format = yaml)` | `{text, encoding, newline, bom, mtime, size, expect, truncated}` (`expect` — штамп тула, `mtime` — мкс) | `not_found`, `not_file`, `not_text` (окно покажет файл двоичным), `refused` (отказ тула — текст в `text`), `denied` | — |
| `fs_write_text` | Т | `id, text \| upload, expect` | тул `write_file(path, text \| content, expect, format = yaml)`; большой текст — чанком из мешка загрузок | `{mtime, size, expect}` | `changed` (штамп не совпал; в значении — свежие `{mtime, size, expect}`), `not_found`, `not_file`, `upload_missing`, `refused`, `denied` | — |
| `fs_list` | Т | `id` | тулы `list_directories` и `list_files` (`format = yaml`) | `{entries, total}`; запись — кортеж как в кадре: `[id, родитель, вид, имя, размер, создан, изменён, флаги]` (время — мкс; флаги — скрытый, только чтение, запечатана — если листинг знает); строки без номера записи дерева не отдаются, но считаются в `total` | `not_found`, `not_dir`, `refused`, `denied` | — |
| `fs_read` | Т | `id, offset, limit` | тул `read_binary_file(path)` → чанк файла; кусок — окном чтения чанка (не больше 1 МиБ); `offset > 0` — из того же чанка (последние 8 файлов), без нового вызова | `{size, hint, bytes}` | `not_found`, `not_file`, `refused`, `denied` | — |
| `role_titles` | Ф | — | модуль ролей `roles_list` обязательной процедурой (нет модуля — пусто) | `{titles: {имя роли: {язык: название}}}` — подпись пачки роли в ленте «Роль: …» на языке окна | — | — |
| `set_default_provider` | — | — | В9 | — | `unavailable` | — |
| `world_pause`, `world_resume` | Ф | — | прямые ядерные `kernel_pause_world_atomic` / `kernel_resume_world_atomic` (арх gui §8б: работают и на паузе); идемпотентны. Флаг паузы окно видит в кадрах — глобальная `kernel_pause`; пока окно показывает живой мир, оно само выводит «Мир приостановлен» и кнопку «Возобновить работу» (`world_resume`) | `{paused}` | — | — |
| `timeline_*` | — | — | recorder отложен | — | `unavailable` | — |

**Наборы сущностей в `read_settings`.** Для узла набора бекенд передаёт `entity_write` из ответа
тула. `writable` даёт разрешение на изменение набора, `fields` — отображение «поле шаблона →
разрешена запись», `other_fields` — разрешение на поля вне шаблона, `readonly` — отображение
«имя сущности → поля только для чтения». Окно использует эти разрешения для полей и операций
над набором, а разметку — для внешнего вида. При отсутствии разрешений набор доступен для
просмотра. Поля старого файла вне закрытого шаблона показываются только для чтения и остаются
в копии при сохранении соседнего поля. У строки с такими полями переименование и дублирование
недоступны, поскольку новая строка содержала бы поля, запрещённые к записи.

`activity_menu_click` для собственных пунктов gui: «Попросить закончить» — функция gui печатает `send_message` с текстом
просьбы лентой GUI (итог — `command_result`); «Завершить немедленно» — `kernel_delete_activity_async(id, cancel=True)`
после зоны и рубильника.

**Зона и своя комната** (решение владельца 02.11): зона намерений с `activity` — жители своей комнаты окна и вложенных
комнат **и сама своя комната** (её рамку окно рисует; ей нужны настройки и пункты модулей, например бюджеты). «Завершить
немедленно» у своей комнаты нет и отказ при нажатии: снесло бы окно, из которого жмут (у корневой — весь мир). Меню
комнаты в окне — правый щелчок по пустому месту внутри рамки; щелчок по подписи рамки — когда движок даст ручку (Д-42).
Поле вкладки настроек активности типа `activity` (значение — id активности) показывает «Показать» и «Настройки…».

## 5б. Виды нод тулов (решение владельца 28.10)

- **Реестр** — в `hello` (`tool_views`) и уведомлением `tool_views` (общее, `{views}`) после скана `.gui` и при правке
  `[views].trusted`: `[{id, module, tools, title, wants_wheel, native}]`. `id` — `<модуль>.<папка>`; `tools` — маски
  имён тулов модуля (`*`, `?`, без регистра); `native` — вид доверенного модуля, окно поднимает его в своей странице,
  иначе — в песочнице.
- `GET /api/tool_view/<id>/source` — текст `view.js` вида (модуль скрипта с `mount(host, api)`; под токеном).
- `GET /api/tool_view/<id>/static/<файл>` — файлы `assets/` вида.
- Данные вида — лента тула из кадров (как у ленты в ноде), действие человека — намерение `send_message` в ленту этого
  тула. Своих намерений у вида нет.

## 5в. Вкладки модулей (решение владельца 29.10)

- **Реестр** — в `hello` (`custom_tabs`) и уведомлением `custom_tabs` (общее, `{tabs}`) после скана `.gui` и при правке
  `[views].trusted`: `[{id, module, tab, title, help, icon, icon_type, order, color, native}]`. `id` —
  `<модуль>.<папка>`; `title`, `help` — банками языков; `icon` — байты файла значка, `icon_type` — его тип; `native` —
  как у видов нод тулов.
- `GET /api/custom_tab/<id>/source` — текст `view.js` вкладки (под токеном); `GET /api/custom_tab/<id>/static/<файл>` —
  файлы `assets/` вкладки.
- **Модель вкладки** — состояние модуля в кадрах (записи состояния модуля: I целиком, P — изменения); бекенд её не
  разбирает, окно отдаёт `view.js` I и список P своего модуля.
- **Действие** — намерение `custom_tab_call` (Ф): `module, tab, op, args, language` → публичная функция модуля
  `gui_custom_tab_call(tab, op, args, context, *, action)` → `{value}` — ответ модуля. Отказы: `no_tab`,
  `no_function`, `failed` (функция упала; текст — причина; WARNING `gui.custom_tab_call_failed`), `bad_command`
  (`op` — не непустая строка или начинается с `gui.`).
- **Файл на скачивание** (02.11, письмо рекордера) — намерение `custom_tab_download` (Ф): те же аргументы, ответ модуля
  на `op` — `{download: {ref, name, size, type}}` (`ref` — значение 078 модуля, бекенд его не разбирает) → `{url, name,
  size}`: одноразовая ссылка, только тому же пользователю, живёт `[downloads].keep_s`. Окно идёт по `url?token=…`
  обычной загрузкой браузера: `GET /api/tab_download/<знак>` — поток с `Content-Disposition: attachment`, байты бекенд
  тянет у модуля окнами `gui_custom_tab_download(tab, ref, offset, size, context) -> bytes` (пусто — конец). Ответ
  модуля без `download` — `failed`; функции байтов нет — `no_function`; знак истёк, взят или чужой — 404; функция
  упала до первой порции — 404 с причиной, посреди передачи — соединение рвётся (WARNING
  `gui.custom_tab_download_failed`). В `view.js`: `api.download(op, args)`; там же `api.activity.show(id)` и
  `api.activity.openSettings(id)` — показать активность в графе, открыть окно её настроек.
- **События вкладки** (30.10) — намерение `custom_tab_event` (Ф): `module, tab, event` (`opened` / `closed` /
  `shown` / `hidden`), `seq` (номер события окна, растёт) → `{}`; модулю — `gui_custom_tab_call` со служебным `op`
  `gui.<событие>`. Событие с `seq` не новее последнего принятого по этой вкладке окна — выброшено (команды идут
  отдельными запросами и могут обогнать друг друга). События одного окна одному модулю доходят по одному и по порядку. `bye` (Ф, без
  аргументов) — окно закрывает страницу (fetch `keepalive` при `pagehide`): модулям окна — `gui.window_gone` сразу.
  Иначе окно без потока дольше `[stream].window_gone_s` — ушло.
- **Модуль открывает свою вкладку** (30.10) — пульт `action.open_custom_tab(tab, data)` в любой функции, вызванной
  действием человека → окну, откуда пришло действие, личное `custom_tab_open {id, data}`: вкладка открывается (открыта —
  вперёд), `data` — ей (`api.opened`, событие `open`).
- **Щелчки в дереве файлов** (30.10) — намерение `files_tree_click` (Ф): `id, click` (`click` / `double`), `kind`,
  `name`, `sealed`, `cut`, `names` → `{}` сразу; модулям с `.gui/files_tree.toml` (`[clicks] enabled = true`) —
  `gui_files_tree_click(entry, click, context, *, action)`, каждому своей задачей. Отказ `bad_command` — аргументы не
  по форме. Падение модуля или нет функции — WARNING `gui.files_tree_click_failed`.
- **Меню записи дерева** (30.10) — как меню активности, цель — запись дерева (`id, kind, name, sealed, cut, names`):
  `files_menu_groups` (Ф) → `{groups}` (`.gui/files_menu/` модулей; `for` — `file` / `dir` / `workdir` / `disk`);
  `files_menu_state {…запись, modules}` (Ф) → `{}`, ответы модулей — личным `files_menu_state {entry, module, items |
  tree | error}`; `files_menu_click {…запись, module, item}` (Ф) → `{error}`. Модулю — `gui_files_menu_state(entry,
  items, context)` и `gui_files_menu_click(entry, item, context, *, action)`, `entry` с `path` от модуля файлов.
  Свои пункты окна: `fs_path {id}` (Ф) → `{path}` (отказ `not_found`) — «Копировать как путь»: путь модуля файлов в
  родном для человека виде (на машине бекенда с Windows — с `\`); `fs_reveal {id}` (Ф) →
  `{}` — «Показать в проводнике» машины бекенда (отказы `unavailable`, `not_found`, `not_local_file`, `failed`); виден,
  только если `hello.files_reveal` (окно на машине бекенда — адрес клиента потока и самого запроса `fs_reveal` —
  петля, — и рабочий стол есть; сервер может слушать и сеть).
- **Вид папки** (30.10) — в дереве модуля файлов: флаг записи `8` — папка запечатана (не раскрывается); свой значок —
  `looks` у I (`[[id, байты, тип]]`) и операция P `('look', id, байты | None, тип | None)`. Описание папки читает модуль
  файлов (форма — за ним).

## 5г. Мир модуля в окне (решение владельца 30.10)

Что за кадры показывает модуль, gui не знает: понятий «запись», «воспроизведение» у него нет.
- **Включить / сдвинуть / выключить** — ключ `world_view` в ответе модуля на `custom_tab_call`: окну вызова — личное
  уведомление `world_view {module, source, position, banner, button, check_s, revision, intent}`;
  выход — `{revision, intent}` без `module` (старое пустое значение также принимается);
  переподключённое окно — поле `world_view` в `hello`. `banner` — надпись плашки, `button` — подпись кнопки возврата
  (тексты модуля; нет — запасные gui). Первая версия — только GUI главной комнаты мира; иначе модулю
  `gui.world_view_ended` (`out_of_zone`).
- **Кадры** — `world_view_frames {fresh, revision}` (Ф) → `gui_world_view_frames(source, cursor, target, context)` модуля →
  `{reset, frames, more, position, revision}` | `{gone: true}` | `{stale: true, revision}`. Курсор держит бекенд;
  `fresh` — начать с I, в том числе после отбрасывания выданной порции. Устаревший ответ не меняет новый курсор.
  Окно: один запрос в полёте, стоит на месте — раз в `check_s` («жив ли»). Отказы: `no_world_view`, `no_function`,
  `failed` (в том числе кадров больше `[world_view].frames_max`). Команда выдаёт порцию кадров без подготовки
  исторических фактов.
- **Тела** — `GET /api/world_view/body/<знак>?hint=<тип>` (токен, сессия — `X-Session`) →
  `gui_world_view_body(source, token, offset, size, context)` окнами по 64 КиБ; тела нет — 404.
- **Возврат** — `world_view_leave {intent}` (Ф) → окну `{revision, intent}` без `module`, модулю
  `gui.world_view_ended` (`user`). Устаревшее намерение не закрывает новый просмотр.
- **Окно на это время.** Кадры живого потока идут в отдельный живой мир: из него — состояния модулей (пульты вкладок
  живые). На экране — мир модуля. Возврат — I-кадр живого мира. Действия, меняющие мир (команды-тулы, меню, правка
  настроек активности), — отказ `world_view` без бекенда.
- **Публикация (17.11, новая реализация после отката).** При `reset` сборщик создаёт отдельную модель и применяет I,
  затем P до `more: false`. Старое представление остаётся до готовности нового. Между порциями и перед публикацией
  проверяется актуальность намерения. Новый reset публикуется как новый мир: привязка графа использует штатный
  `engine.clearWorld()` перед тиком, затем `spawn/spawnRoom/addEdge` через очередь команд. Движок не изменяется.
  Владелец разрешил пересоздание: ручные размеры и геометрия не сохраняются; положение камеры не задаётся заново.
- **Готовность.** После принятия целой модели зеркалом окно подтверждает `world_view_shown {revision, intent}`.
  Бекенд принимает подтверждение только для завершённой актуальной ревизии. Вкладка получает `world_view` со стадией
  `loading/published/ready/error/idle` через `api.worldViewState` и событие. При публикации
  `api.worldViewState.hasInterface` сообщает, есть ли живая активность тула `launch_gui` в применённой модели.
  «Вернуться сюда» доступно только после подтверждения выбранной позиции при `hasInterface: true`.
  При загрузке кнопка показывает крутилку. Ошибка убирает крутилку и оставляет действие выключенным.
  `api.worldView.begin()` выдаёт намерение немедленно; `api.call(op, args, {intent, shown})` передаёт его и подтверждение
  во внешних полях команды `world_view_intent/world_view_shown`. Проверенное подтверждение попадает в
  `context.world_view_shown`; рекордер дополнительно проверяет источник и позицию под своим замком операций.
- **Исторические адресаты.** `message_targets` с `world_view_shown: {revision, intent}` запрашивает
  исторические факты из цепочки подтверждённой позиции. Сессия, ревизия и намерение проверяются перед
  подготовкой, между кадрами и перед выдачей ответа. Клиент также отбрасывает результат устаревшего запроса.
  Для готовой позиции из кеша сохраняются проверки версий модулей и области записи. Ответ имеет форму
  `{rights: {id: {targets, cross}}, incomplete}`. Устаревшая позиция даёт `stale_world_view`,
  недоступная подготовка или проверка — `unavailable`.

- **Архивные вложения.** `archive:<revision>:<intent>:<chunk_id>` адресует вложение подтверждённой позиции
  текущей сессии. GUI ведёт отдельный кэш этой позиции и снимает доступ к её источникам при смене позиции.
  При скачивании GUI проверяет подтверждение и обращается к поставщику архивного тела. Скачивание не расходует
  бюджет предпросмотра. GUI обслуживает ленты основного записанного мира. Адресацию дочерних миров поддерживает
  читатель ядра (`090` §4), а разбор их кадров для показа в GUI относится к отдельной доработке.

## 5а. Просмотрщики (Э9)

- **Сообщения iframe.** При обмене между окном и песочным просмотрщиком поле `type`
  начинается с `intergentum:`. Вызов и ответ используют `intergentum:call` и
  `intergentum:reply`. Показ, скрытие и восстановление состояния используют
  `intergentum:show`, `intergentum:hide` и `intergentum:restore`.
- **Реестр** — `hello.viewers` для типов и `hello.viewer_documents` для версий документов.
  Общее уведомление `viewers` несёт `{types, documents}` при изменении регистрации.
  Каталог `types` имеет вид
  `{тип: {viewer, interactive, wants_wheel, backend, view, native, inline}}` (`inline` — показ прямо в ленте: поле `inline` манифеста, нет — маски `[viewer].inline_types`, по умолчанию пусто; иначе в ленте — карточка «Открыть / Скачать», просмотр — вкладкой справа; картинки лента рисует сама; решение владельца 03.11; `native` — модуль в `[views].trusted` модуля gui:
  окно может поднять просмотрщик в своей странице, без песочницы — решение владельца 28.10; `view` — раздел `[options.view]` манифеста, словарь
  простых значений; фронтенд кладёт его в кадр как `viewer.options`). Тип — **нормализованная подсказка** (арх gui §4: правило ядра —
  нижний регистр, всё кроме латиницы, цифр и `_` → `_`; `image/png` → `image_png`): фронтенд нормализует подсказку
  чанка тем же правилом и ищет в реестре. `viewer` — id просмотрщика `<модуль>.<папка>`.
- `GET /api/viewer/<id>` — документ песочной страницы. Встроенная форма запрашивает
  `/api/viewer/<id>/embedded`. При HTTP 404 заголовок `X-Viewer-Error` уточняет причину:
  `unregistered` — ID отсутствует, `not_embedded` — встраивание не разрешено,
  `missing_files` — отсутствует файл документа, `unreadable_files` — ошибка чтения,
  `encoding` — документ не декодируется. Диагностика показывает ID, HTTP-код и причину.
- `GET /api/viewer/<id>/static/<файл>` — файлы `assets/` просмотрщика.
- `POST /api/viewer/<id>/call` (заголовок `X-Session`) — тело `VIEWER_CALL`; ответ: 200 (байты со своим типом либо
  `VIEWER_RESULT`), 400 (тело не запись), 403 (сессии нет), 404 (нет просмотрщика / бекенда; источник неизвестен,
  отпущен или чужой сессии), 409 `changed` (файл под чанком-ссылкой поменялся — окно открывает файл заново), 502 (бекенд
  упал; текст без стека), 504 (вышел `[viewer].call_timeout_s`).
- **Источник просмотрщика** (решение владельца 03.11: просмотрщик открывает и вложение, и файл; `view_sources.py`):
  id бинарного чанка из кадров окна либо знак файла. Файл — намерением `view_file_open { id }` (Т): номер записи
  дерева → `read_binary_file` модуля файлов лентой GUI-активности по правам окна → `{source, viewer, type, size}`
  (`viewer` — запись реестра по подсказке типа или `None`). Знак — только своей сессии; держится до
  `view_file_close { source }` (Ф) или ухода сессии (подметает такт); на сессию — не больше `[viewer].open_files_max`
  (сверх — самый давний отпускается).
- **Источник из записи** — `archive:<revision>:<intent>:<chunk_id>`. Сессия, ревизия и намерение должны
  соответствовать подтверждённой позиции (§5г). Распознавание, открытие просмотра и рендер используют один
  читатель позиции. Бекенд получает исходный ID и мету из записи. Устаревший или чужой источник недоступен.
- **Общие операции gui** (решение архитектора 27.10) — `op` на `gui.` отвечает сам gui любому просмотрщику, с бекенд-частью
  и без (имена на `gui.` бекенд-частям не достаются): `gui.info` → `VIEWER_RESULT` `{size, type}`; `gui.body`
  (`offset`, `size` — по желанию) → байты тела чанка (окно) типом из подсказки; `gui.asset` (`name`) → файл из `assets/`
  просмотрщика (путь с якорем). Больше 64 МиБ за раз — 413 (читать окнами); неизвестная операция, нет файла — 404.

## 6. Уведомления (`NOTICE.kind`)

| вид | общее / личное | `value` | когда | этап |
|---|---|---|---|---|
| `hello` | личное | `session, gui` (id своей GUI-активности), `room`, `user`, `position`, `kernel_language`, `languages`, `language_next`, `caps`, `look`, `lan_urls` (ссылки для входа из сети; пусто — сервер слушает только этот компьютер), `qr` (SVG-текст QR первой ссылки или None), `viewers, viewer_documents` (каталог просмотрщиков, §5а), `tool_views` (реестр видов нод тулов, §5б), `custom_tabs` (реестр вкладок модулей, §5в), `world_view` (§5г), `files_reveal` (бекенд может показать запись дерева в проводнике) | первой записью нового потока | Э2 (`viewers` — Э9) |
| `system` | общее | `kernel_language, languages, language_next` | после `change_language`, после смены настроек ядра | Э5 |
| `settings_changed` | общее | `{target: str}`, где `target` — имя модуля или `kernel` | **[🔧 FIX: решение владельца 18.11.2026, обновление формы настроек]** событие ядра `module_settings_changed_atomic`; передаётся только имя цели, значения и разметку настроек браузер получает отдельной командой `read_settings` | 18.11.2026 |
| `caps` | общее | изменившиеся ключи: `draw_links, erase_links, cancel_waits, create_agent, send_message, empty_task, note_one, note_two` (полный набор — в `hello`; `send_message` — право на тул отправки, которым действует GUI: им выключаются поле ввода и «написать всем») | права — при подключении окна и по «права изменились» своей GUI, смене `[actions]`; `empty_task` — по рождению и смерти агентов зоны; тактом — никогда (решение 26.10) | Э7 |
| `look` | общее | `agent_size: [w, h], tool_size: [w, h], nav_hint: bool, link_len_mul: float, clock: {header, plate, format, flash}`. `link_len_mul` задаёт множитель дистанции укладки связей | подключение (в `hello`), правка `[nodes]`, `[canvas]` или `[clock]` | Э4 |
| `command_result` | личное | `request, status, reason, text, value` | итог команды-тула | Э5 |
| `menu_state` | личное | `activity, module, items \| tree \| error, text?` | ответ модуля о своих пунктах | Э4 |
| `palette_items_changed` | общее | `module, palette` | событие модуля-владельца палитры | Э4 |
| `grants_changed` | общее | `activity` | событие модуля ролей | Э7 |
| `pulse` | общее | `from, to, tool` | отправлено сообщение: адресат в аргументах — при рождении тула; без адресата (`send_to_parent`) — по факту доставки, когда тул кончился | Э7 |
| `wait` | общее | `tool, from, target, on` | ожидание началось / кончилось | Э7 |
| `waits` | личное | `list: [{tool, from, target}]` | подключение | Э7 |
| `viewers` | общее | `{types, documents}` (§5а) | регистрация или снятие просмотрщика после старта | Э9 |
| `tool_views` | общее | `{views}` — реестр видов нод тулов целиком (§5б) | после скана `.gui`, при правке `[views].trusted` | 28.10 |
| `custom_tabs` | общее | `{tabs}` — реестр вкладок модулей целиком (§5в) | после скана `.gui`, при правке `[views].trusted` | 29.10 |
| `world_view` | личное | `{module, source, position, banner, button, check_s}` или `null` (§5г) | ответ модуля с `world_view`; возврат | 30.10 |
| `custom_tab_open` | личное | `{id, data}` — модуль пультом открыл свою вкладку в этом окне (§5в) | `action.open_custom_tab` в функции, вызванной действием человека из этого окна | 30.10 |

Поле `hello.kernel_version` содержит версию подключённой системы. Карточка «О системе» берёт версию из приветствия,
поэтому при просмотре записи показывает версию запущенной системы.

## 7. Коды отказов (`reason`)

`bad_command`, `unknown_intent`, `no_session`, `failed`, `unavailable`, `out_of_zone`, `activity_gone`, `floor_off`,
`no_tab`, `no_function`, `no_palette`, `no_target`, `already`, `denied`, `empty_message`, `task_required`,
`bad_empty_task`, `upload_missing`, `upload_too_large`, `upload_offset`, `language_unsupported`, `not_waiting`,
`changed`, `timeout`, `out_of_room` (выбран обычный тул, а цель в другой комнате), `unrecognized` (под вызовом нет
ответа распознавателя: его нет или вызов не опознан — например, тула нет), `no_answer` (тул кончился, слот не заполнен —
пересылки нет), `bad_settings` (ответ тула чтения настроек — не копия настроек: отказ тула, текст в `text`),
`bad_target` (цель настроек — не строка), `bad_changes` (изменения настроек — не список пар «ключ → значение» или
ключ неверный), `not_applied` (тул настроек не записал или записал не то), `upload_incomplete` (вложение не догрузилось за `[uploads].wait_s`). Новый код — строкой сюда; фронтенд показывает незнакомый код текстом `text`.
