<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# Отчёт захода 2.5 — модуль ролей `roles`

ТЗ: `docs_ru/dev/TZ/TZ_phase2/TZ_phase2_05_roles.md`. Ветка `claude/zen-albattani-djtg2t`. Микрозаходы ядра К-1…К-3 —
отдельными коммитами с маркером `kernel`; соседи (распознаватель, пересылка, инференс, bootstrap) — отдельными
коммитами модулей.

## Сделано

**Ядро (маркер `kernel`, тесты до кода)**
- К-1 — `kernel_replace_messages_by_meta_atomic`: пара «ключ + значение», «не нашлось — положить по индексу»
  (`insert_at`), возврат вынутых сообщений (`2c17e23`).
- К-2 — `kernel_dump_strict_yaml_non_atomic`, пара к разбору строгого YAML (`2c17e23`).
- К-3 — `kernel_get_template_data_names_non_atomic`: имена мира данных шаблона, в том числе внутри `{{#iif}}`
  (`8fde646`).

**Модуль ролей `modules/roles/`**
- `names.py` — конвенция имени (единственное место разбора); `assertions/names.py` — `roles.depth_in_range`,
  `roles.descendant_of`.
- `rolefile.py` — разбор файла роли (шапка строгим YAML, английские ключи, `titles`/`description` с `ru`/`en`).
- `catalog.py` — поиск `.roles` загруженных модулей (рабочая папка — по настройке, по умолчанию выключена),
  коллизии `модуль:имя`, дубль в одной папке — первый по алфавиту и WARNING `roles.duplicate_role_name`.
- `build/` — сборка набора: рендер прозы, описания тулов и резолверы владельцев пачкой по процедуре 060, проза
  ограничений, права и запреты текстом К-2, `additionalmessages` без повторов, табу и триада, бюджет; роль по пути —
  только внутри папок загруженных модулей (решение 22.10, вариант Б).
- `install.py` — установка, снятие, опознание одной операцией К-1; идемпотентное назначение; поиск агентов по роли
  `find` (режимы `current` / `nested` / `all`).
- `tools/roles.py` — `list_roles`, `set_role`, `assign_role`, `assign_role_interroom`, `remove_role`, `revoke_role`,
  `revoke_role_interroom`, `get_role`, `get_agent_role`, `find_agents_by_role`; повтор той же роли — `tool_noop=true`.
- `tools/agents.py` — `create_agent` (алиас `spawn_agent`), `create_agent_extended`; прицел — `inference_adjust`;
  рестарт со сверкой по потомку.
- `tools/agent_room.py` — комнатный `create_agent_room` (функция настройки ставит задачу; набор + задача в пустую
  ленту корневого; ошибка — текст и снос комнаты; доделка после снимка; эпоха против задач прошлой жизни).
- `handlers/requests.py` — `roles.assign`, `roles.revoke` (дальняя ветка межкомнатных близнецов).
- `public/api.py` — `roles_name_depth`, `roles_name_chain`, `roles_name_is_valid`, `roles_list`, `roles_build`,
  `roles_set`, `roles_remove`, `roles_identify`, `roles_find_by`; `public/describe.py` — резолвер
  `get_tool_description_variable_value` (`{{role_announces}}`, анонс ⇔ право); `public/gui.py` + `.gui/` — палитра
  «Роли» и вкладка «Права» (роль — вызовами тулов, права — только чтение через `recognizer_parse_right`).
- `texts.py` — английский банк ответов с вариантами.

**Соседи**
- Распознаватель: `recognizer_parse_right` (`82f17b0`).
- Пересылка: `tool_noop` в белом списке переносимой меты (`7fa6f21`).
- Инференс (`199f293`): права читает `recognizer_parse_right` (свой разбор YAML прав снят); без распознавателя тулы
  не объявляются, разовый WARNING `inference.recognizer_unavailable`; новые `inference_get_provider_count`,
  `inference_get_provider_list`.
- bootstrap (`837d74b`): корневой агент рождается с набором роли — `roles_build` до создания комнаты, набор + задача
  одной операцией; табель — bootstrap критический с md5 (`53d59bb`).

**Дозаход 23.10 (решения архитектора)**
- Доп-роли (арх §8, v26.53-d): аргумент `additional_roles` у `set_role`, `assign_role`, `assign_role_interroom`,
  `create_agent`, `create_agent_extended`, у `roles_build` / `roles_set` и в запросе `roles.assign`; одно имя строкой или
  YAML-список. От доп-роли — только права и запреты (и `additionalmessages` их тулов без повторов), каждая пачка под
  своим `role_filepath`; основная пачка первой; смена и снятие роли снимают все пачки (решение 23.10, вариант а);
  повтор с тем же составом — «уже такая» (ключ `roles.additional` на основной пачке); смертельная триада — по
  объединению прав. Не роль среди доп-ролей — отказ всей установке.
- Подбор детализации (арх v26.53-cf; решения 23.10 В1–В3): окно модели — у инференса (живому агенту
  `inference_get_context_window`, будущему ребёнку `create_agent` — новая `inference_get_child_context_window` с
  прицелом, до рождения: роль ложится при рождении, живую ленту не будит); постоянка на lod=1 больше
  `[lod].budget_fraction` окна — спуск шагом 1 / наибольшее число веток `{{#lod}}` (новая дверь ядра
  `kernel_get_template_lod_branch_counts_non_atomic`), дно — WARNING `roles.lod_floor`; `roles.lod` и
  `roles.budget_left` — на сообщениях основной пачки (едут той же заменой). Найдено и исправлено: описание тула без
  ключей, но с блоком `{{#lod}}` уходило в право сырым текстом (тест падал до правки).

**Регламенты:** навык `modules` — таблица служебных субкаталогов, договор `.gui`, разметка `#@` (`45e99d7`); GIL и
концепт 110 (`fceda8c`, `1fcaf3d`).

## Не сделано

- Текст методологии выбора модели в описании `create_agent` (ТЗ §1.2). Резолвер на ключи
  `{{inference.provider_count}}` / `{{inference.provider_list}}` уже отвечает (дозаход 23.10), но в описаниях тулов
  этих ключей пока нет.
- По ТЗ не в заходе: Grant-API и выдача отдельного права из GUI (TODO §2.14), LOD, доп-роли, сворачивание описаний,
  стоковая роль `concierge`, блокировка прав.

## Вопросы архитектору

**1. «Шустрый» ребёнок `create_agent` теряет свой ответ — решено архитектором 23.10.** Тело `create_agent` пишет
«агент создан» в свою ленту до задачи субагенту и завершается без значения (`2fa0a44`); тот же класс гонки у
`run_in_background` — слот нагрузки помечается `forward_group` (`d702740`), пересылка пропускает пустые помеченные
(`3de893e`). Обе трассы шустрого случая — детерминированно, воротами (`create_agent_fast`,
`run_in_background_fast_child`). По пути — микрозаход ядра `cas_` (ТЗ `TZ_kernel_cas`): лента — живой объект,
«сравнить поколение и изменить» отдельными дверями.

**2. Ключи `{{inference.provider_*}}` — кто отвечает — решено архитектором 23.10: всегда владелец тула** (резолвер
ролей зовёт функции инференса). Сделано 23.10: данные у инференса по процедуре 060 собирает сборка набора перед
описаниями (`build/providers.py`), резолвер отвечает из готового; без данных — «провайдер один», число — числом.

## Что нашёл в канонах

- Арх bootstrap §14а, строка `bootstrap.role_unavailable`, и строка о `all_modules_loaded_atomic` — `roles_set(активность,
  роль)` после рождения; теперь `roles_build` до рождения, набор + задача одной операцией.
- Арх bootstrap §3: «критический, в табеле с md5» — в табеле записи не было (исправлено решением 23.10).
- Арх инференса §7.1 п.2 — свой разбор YAML прав; теперь `recognizer_parse_right`. §8 — нет функций провайдеров.
  §14а — нет кода `inference.recognizer_unavailable`.
- Инференс до правки: фильтр машины прав брал логическое значение от словаря `{allowed, reason}`, а это всегда «истина»,
  поэтому запрещённый тул объявлялся модели. Исправлено, тест падал до правки.
- Арх 078 §3 — нет таблицы меток записей модулей (письмо сессии GUI; ответ: модулям — с `0x10000` блоками по
  `0x1000`, gui — `0x10000–0x10FFF`).
- Реестр 120 — нет `roles.params` (полулокальный, на сообщениях набора: параметры рендера; по ним — идемпотентность
  назначения) и `roles.task` (полулокальный, метка сообщения-задачи для сверки при рестарте).
- Приложение таймаутов — `create_agent` 600 (ТЗ §9).
- Арх ролей §14а — нет кодов `roles.duplicate_role_name` и `roles.description_resolver_missing`.
- Арх 040 §6.4 — дверь К-3 `kernel_get_template_data_names_non_atomic`.
- Арх ролей и навык `modules` §11.1 — вкладка «Права»: ответ `set` с `calls` (принято сессией GUI 22.10).

## Новые имена

- Ядро: `kernel_get_template_data_names_non_atomic` (К-3), `kernel_dump_strict_yaml_non_atomic` (К-2), параметры К-1.
- Роли: `roles_find_by` (по ТЗ), обработчики `roles.assign`/`roles.revoke`, ключи `roles.params`, `roles.task`, `roles.additional`, `roles.lod` и `roles.budget_left` (на сообщениях пачки), аргумент `additional_roles`, настройка `[lod].budget_fraction`, код `roles.lod_floor`, код
  `roles.duplicate_role_name`.
- Распознаватель: `recognizer_parse_right`. Инференс: `inference_get_provider_count`, `inference_get_provider_list`,
  код `inference.recognizer_unavailable`.
- Оснастка: `TracesCase.TRACES_FILE`, `InterroomProcessCase.COMPANION_DIR`/`TABLE`/`prepare_set`, `RolesStandCase.allow_loud`.

## Тесты

- Стенд ролей — 123 сценария (`tests/stand/roles/scenario_*.py`), в своём интерпретаторе (обёртка
  `test_roles_stand.py`): в общем прогоне стенд занимал пакеты `modules.inference`/`modules.recognizer` и ломал стенды
  соседей — найдено и исправлено в этом заходе. Тишина — в каждом сценарии (`allow_loud` для нарочных оповещений).
- Golden-трассы 110 с ролями (`tests/e2e/recognizer/scenario_role_traces.py`, эталоны `tests/golden/traces_110/roles.toml`):
  §8 набор принимает распознаватель (деревья, `uses`, запрет), §9 смена роли (отзыв, слабое переживает), §11
  `finish_task` по праву роли, §5 `create_agent` (ребёнок на своём провайдере, эскалация ответа).
- Процессы (`tests/e2e/roles/scenario_process.py`): `create_agent_room` с `isolation=process`, `*_interroom` через
  границу мира.
- Соседи: стенд распознавателя (`recognizer_parse_right`), инференса (`scenario_rights.py` с настоящим распознавателем —
  свой интерпретатор; функции провайдеров), bootstrap (роль из `roles_build`, без модуля ролей, роль не собирается).
- Полный быстрый прогон `python -m tests` (23.10): 3317 тестов, одно падение вне захода —
  `tests/contract/sync/test_busy_cell.py::test_entry_in_a_layer_thread_against_closing_never_slips_through`: тест
  предполагает, что поток не успеет сделать все попытки до `close()`; под нагрузкой успевает, отказов ноль — падает
  предпосылка, не свойство. Отдельно — 5 из 5 зелёные. Слой `sync/` в этом заходе не тронут; нужен ворот вместо
  расчёта на тайминг (заход области `sync`).
- Падали до правки: стенд в общем прогоне (11 ошибок), фильтр запретов инференса, описания аргументов из права, тесты
  bootstrap, `roles_find_by`, contract-тесты К-1…К-3.

## Чеклист (`general-coding` §10, `modules` §15)

- ✓ Раскладка; `main.py` — восемь функций и регистрации; тела в подпапках.
- ✓ `init`/`unload` — порядок; выгрузка без автоснятий (тест).
- ✓ Состояния модуля нет (`None`); пер-туловая тройка — рестарт (`restart_body`), сверка у `create_agent`.
- ✓ Числа — в `settings.toml` с `#@`.
- ✓ Публичные функции — честные классы; чужие — по процедуре 060 без хелперов.
- ✓ Ни сторонних пакетов, ни голого внешнего мира; линтер — 0 нарушений.
- ✓ Ядро — только микрозаходами К-1…К-3 с маркером `kernel`, отдельными коммитами.
- ✓ SPDX-заголовки; сторож канона; табель (roles, inference, bootstrap).
- ✗ Правки канона — списком выше, вносит архитектор.

## Готовые механизмы

Взято готовым: замена сообщений по мете (К-1 расширил существующую дверь), рождение агента со стартовыми сообщениями,
комнатный тул с корнем-агентом, рендер и включения ядра, деревья утверждений и их проза, строгий YAML ядра, слой запросов
ядра между мирами, `inference_adjust`, вариативные строки рендером ядра, `kernel_get_descendants_atomic`, оснастка
стендов и трасс соседей (параметризована, не скопирована). Новое — только перечисленное в «Новых именах»; готового не
было (греп по коду и `MECHANISMS.md`).
