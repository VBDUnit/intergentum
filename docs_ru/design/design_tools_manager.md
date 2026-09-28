<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# DESIGN: менеджер тулов — проект реализации (заход 1.10)

> Проектная записка исполнителя захода 1.10, переписанная после обсуждения с архитектором. Вопросы, доводы и
> вердикты — в приложении к ТЗ `docs_ru/dev/TZ/TZ_phase1_10_appendix_verdicts.md`; оно первично. Здесь — как
> вердикты ложатся на код: классы, файлы, обвязка шаг за шагом, стыки с существующими менеджерами, перебор
> состояний под многопоточность. Правило захода: прежде чем заводить сущность — проверить, нет ли готовой.

## 0. Факты, которые определили форму

1. **Тул — регистрация по имени; работа тула — жизнь инструментальной активности.** Три сущности с разным временем
   жизни: неизменяемая регистрация `Tool`, состояние тула (`enabled`, `deleting`), запись исполнения. Производные
   состояния (число живых активностей) не хранятся — вычисляются по реестру активностей.
2. **Под замком ядра ни строчки тела.** Создание активности регистрирует исполнение и ставит задачу-обвязку; всё
   остальное — в задаче. Финал — одна атомарная операция без асинхронного окна между записью результата, событием и
   удалением.
3. **Ограничение актов — механика менеджера актов**, менеджер тулов её лишь переиспользует: скоуп по флагу тула
   вокруг тела, антискоуп у ядра там, где оно действует само.
4. **Живая активность уже умеет всё с лентой** (`kernel/entities/activity.py`): контекста тула с методами нет; телу
   отдаётся его активность.
5. **Аргументы — параметрами тела и полем записи активности; первое сообщение — проекция** в строгом YAML.

## 1. Слои и файлы

```
kernel/acts/scope.py       — allowed_acts_scope / unrestricted_acts_scope, проверка имени по шаблонам
kernel/acts/act.py         — проверка скоупа на входе конвейера (до события «перед»)
kernel/atomic.py           — антискоуп в _OperationScope; сброс ограничения в detached_context()
kernel/system_acts.py      — антискоуп в обёртках системных актов
kernel/lib/wildcards.py    — разборщик шаблонов * и ? (общий для актов и поиска тулов)
kernel/lib/strict_yaml.py  — читатель и писатель строгого подмножества YAML
kernel/tools/
  __init__.py, errors.py
  model.py                 — Tool, ToolArgument, ToolChanges, ToolInfo, GroupInfo, RunningTool, SimpleToolRegistration
  gates.py                 — проверки регистрации
  texts.py                 — банки служебных текстов (ru/en): вводная и завершающая строки, ошибка, таймаут, прервано
  harness.py               — задача-обвязка; тело-ждун комнаты
  manager.py               — KernelToolManager: реестры, функции ядра, тикер таймаутов, асинхронное удаление
kernel/entities/activity.py — arguments и признак проверки у ToolActivity; RoomActivity и наследники; стартовые
                              сообщения и функция-проверка в параметрах
kernel/activities/manager.py — швы создания и удаления; kernel_try_create_room_atomic / kernel_create_room_async;
                              kernel_delete_activity_async; заглушка секретов; формат первого сообщения
kernel/activities/model.py  — format_first_message / format_tool_call через strict_yaml
kernel/globals/manager.py   — kernel_wait_world_resumed_async; глобальная переменная kernel_language при старте
kernel/acts/builtin/sys/    — атомарный акт sys.locale
kernel/settings.py          — kernel_language, tools_timeout_tick, tools_wait_quantum
kernel/rules/               — умолчание языка из ядра; format='yaml'
kernel/kernel.py            — подсистема ('tools', KernelToolManager) последней; свойство Kernel.tools
```

## 2. Система классов

### 2.1. `Tool` (frozen)
`name`, `aliases`, `description` (словарь языков; `ru` и `en` обязательны), `group`, `visible`, `required`,
`external` (флаг внешнего взаимодействия), `meta` (кортеж пар), `arguments` (кортеж `ToolArgument`), `body`
(корутина-функция, наружу не отдаётся), `wraps_next_call`, `default_timeout` (int секунд, 0 — вечный, кламп в
[0, 2⁶⁴)), `timeout_text` (словарь языков или `None`), `owner`. Изменение тула — подмена записи новым `Tool`.

### 2.2. `ToolArgument` (frozen)
`name` (алфавит имён тулов; `tool` зарезервировано), `kind` (`text` | `chunks`), `description` (словарь языков),
`optional`, `secret`.

### 2.3. Состояние тула — `_ToolState`
`enabled`, `deleting`, побудка ожидающих «ноль живых». Меняется только под `KernelLock`.

### 2.4. Исполнение — `_Execution` и снимок `RunningTool`
`activity_id`, `tool_name`, `owner`, `room_id`, ручка задачи, `started`, `stage` (`waiting_loop` → `checking` →
`running` → `finishing`), `stop_reason` (`None` | `deleted` | `timeout` | `unloaded` | `shutdown`), `deadline`.

### 2.5. Параметры запуска
`ToolLaunchParams(tool_name, arguments, meta, *, launch_check=None, start_messages=())`;
`AgentActivityParams(meta, *, start_messages=())`. Функция-проверка: корутина-функция без аргументов, возвращает
`True`/`False`; ядру её содержимое безразлично.

### 2.6. Активности
`ToolActivity` получает поля `arguments` (frozen, те же, что в параметрах; секретные — заглушкой) и
`launch_checked` (bool). `RoomActivity` (абстрактный, наследник `ToolActivity`) → `LocalRoomActivity`;
`RemoteRoomActivity` (абстрактный) → `RemoteProcessRoomActivity`, `RemoteContainerRoomActivity`. Конструкторы
внутренние. Прежний `Room` переименован в `RoomActivity` (код и тесты 1.7).

### 2.7. Прочее
`ToolChanges` (frozen, все поля необязательны: описание, аргументы, meta, группа, видимость, обязательность,
`wraps_next_call`, таймаут, текст таймаута — не имя, не алиасы, не флаг); `ToolInfo` (всё, кроме тела;
`describe(language=None)` → язык системы, откат на `en`); `GroupInfo`; `SimpleToolRegistration(tool, act_name)`.

## 3. Функции ядра менеджера тулов

| Функция | Класс |
|---|---|
| `kernel_register_tool_atomic(name, body, description, arguments, *, aliases=(), group=None, external=False, meta=(), visible=True, required=True, wraps_next_call=False, default_timeout, timeout_text=None)` | атомарная |
| `kernel_register_simple_tool_atomic(…, categories, external, compress_prompt=None)` | атомарная |
| `kernel_update_tool_atomic(name, changes)` | атомарная |
| `kernel_delete_tool_atomic(name)` / `kernel_delete_tool_async(name)` | атомарная / асинхронная |
| `kernel_set_tool_enabled_atomic(name, enabled)` | атомарная |
| `kernel_find_tool_atomic(text, include_aliases=False)` → `(ToolInfo, found_by_alias)` или `None` | атомарная |
| `kernel_tool_exists_atomic`, `kernel_get_tools_atomic`, `kernel_get_tools_in_group_atomic`, `kernel_find_tools_atomic(pattern, max_results)`, `kernel_get_tool_info_atomic`, `kernel_get_group_info_atomic` | атомарные |
| `kernel_get_current_tool_atomic()` / `kernel_get_current_activity_atomic()` | атомарные |
| `kernel_get_running_tools_atomic()` | атомарная |

Производные пары событий — у каждой мутирующей операции. Смысловые события: `tool_activity_finished_atomic`
(нагрузка: `activity_id`, `tool_name`, `room_id`, исход `result` | `void` | `error` | `stopped`, причина остановки,
текст ошибки) и `tool_body_finished_after_delete_atomic` (тело завершилось после удаления активности).

## 4. Гейты регистрации
Имя и алиасы по алфавиту, без `kernel_` (регистронезависимо), попарно различны; тело — `inspect.iscoroutinefunction`;
аргументы — имена уникальны, `tool` зарезервировано, вид `text`/`chunks`; описания тула и аргументов — словарь с
непустыми `ru` и `en`; коллизии строк в одном пространстве имён и алиасов; строки тула в асинхронном удалении заняты;
таймаут — целое неотрицательное с клампом. Опциональный без группы → `additional_tools`.

## 5. Исполнение

### 5.1. Создание (под замком, шов менеджера активностей)
1. Найти тул по имени или алиасу (в активность — каноническое имя). Нет / удаляется — «тула нет»; выключен —
   «тул отключён».
2. Формальная проверка аргументов по схеме: неизвестное имя, нет обязательного, не тот вид — ошибка, активность не
   создаётся.
3. Запись активности: владелец — модуль-владелец тула; `arguments` — с заглушками секретов; `launch_checked`.
4. Первое сообщение (§6); стартовые сообщения — следом.
5. Запись исполнения (`waiting_loop`), задача-обвязка с `detached_context()`; цикла нет — в очередь ожидания,
   стравливается по сигналу «цикл запущен» (постановка и стравливание — под замком).

### 5.2. Задача-обвязка (вне замка)
1. Кадр `ActionFrame(kind='tool_body', module=владелец, activity=id, room=комната, entity=имя)`;
   `allowed_acts_scope(("*",))` при флаге, `allowed_acts_scope(())` без него; счётчик таймаута с нуля.
2. Стадия `checking`: функция-проверка вызывающего (если есть) в кадре `module_function` модуля-вызывающего;
   `False` или исключение — финал «ошибка», тело не вызывается.
3. Стадия `running`: `await body(**{имя: настоящее значение})`; неуказанный опциональный не передаётся.
4. Исход: строка / чанк / кортеж / `Message` → финальное сообщение; `None` → ничего; исключение → сообщение об
   ошибке + `tools.body_error` (ERROR); `CancelledError` → по `stop_reason`.
5. `finally`: стадия `finishing`, снятие кадра и скоупа, снятие счётчика таймаута.
6. Одна атомарная операция финала: активность жива — финальное сообщение, `tool_activity_finished_atomic`, удаление
   внутренней дверью (без защиты корневой: штатная смерть корневой-тула и самой комнаты); активности нет (снесли
   снаружи) — событие `tool_body_finished_after_delete_atomic` и WARNING (для ждуна — без оповещения); запись
   исполнения снимается.

### 5.3. Остановка
| Кто | `stop_reason` | Что происходит |
|---|---|---|
| `kernel_delete_activity_atomic`, снос комнаты | `deleted` | причина под замком, отмена в поток цикла; финал молчит |
| `kernel_delete_activity_async(cancel=True)` | `cancelled` | отмена, ожидание завершения обвязки по Правилу 3 (тело останавливается при живой активности: «прервано» в ленту, событие «завершила»), затем атомарное удаление |
| тикер таймаута | `timeout` | замечание о таймауте (свой текст тула или банк) → событие → удаление |
| выгрузка модуля (1.13) | `unloaded` | интерфейс: «прервано: модуль выгружается» |
| завершение ядра | `shutdown` | задачи отменяются, финал молчит |

Отмена всегда через `call_soon_threadsafe(task.cancel)`.

### 5.4. Тело-ждун комнаты
Внутреннее тело ядра вне реестра тулов: имя `room`, владелец `kernel`, таймаут 0; ждёт смерти корневой по Правилу 3
(квант + «комната жива», побудка из шва удаления); проснулся → снос содержимого комнаты без самой комнаты (общий
итеративный post-order) → `None`. Функция «повесить нового ждуна на живую комнату» — для 1.15.

### 5.5. `kernel_delete_activity_async(activity_id, cancel=True)`
Инструментальная: `cancel=True` — §5.3; `cancel=False` — ожидание естественной смерти. Агентная — немедленно
`kernel_delete_activity_atomic`. Комната — отмена ждуна и снос / ожидание.

## 6. Первое сообщение
Строгий YAML: `# <вводная строка на языке системы>`, аргументы (`имя: значение`; многострочное — `|`), вложения —
имя значением, тип комментарием, чанк следующим чанком сообщения сразу за строкой; `# <завершающая строка>`. Без
аргументов — одна строка-комментарий. Секретные — `[секретный аргумент скрыт]` / `[secret argument hidden]`.
Дополнения модулей — после завершающей строки отдельным документом после `---`. Писатель — `strict_yaml`.

## 7. Скоуп актов
`kernel/acts/scope.py`: `contextvars`-переменная «действующее ограничение» (кортеж шаблонов или `None`);
`allowed_acts_scope(patterns)` заменяет, `unrestricted_acts_scope()` снимает; выход восстанавливает.
`ExternalAct.run` / `run_async`: ограничение есть и имя не подходит → `ActNotAllowedInScopeError` до события «перед».
Антискоуп: `_OperationScope` (атомарные и долгие операции), обёртки `system_acts`, собственные вызовы актов
менеджеров; `detached_context()` сбрасывает. Правило «последний скоуп заменяет предыдущие» — намеренно.

## 8. Таймауты
Объявление при регистрации; переопределения оператора — словарь «модуль → {имя тула → секунды}» через шов
`_set_module_timeout_overrides(module, overrides)` для 1.13; действующее значение — при создании активности.
Тикер — `AsyncPeriodicTimer` с периодом `tools_timeout_tick` (1 с); такт пропускается при `kernel_pause`;
просроченным — причина `timeout` и отмена. I-состояние для снимков — счётчики по активностям (интерфейс).

## 9. Язык системы
Настройка `kernel_language` (`ru` | `en` | `auto`, по умолчанию `auto`); акт `sys.locale` (атомарный);
глобальная переменная `kernel_language` при старте менеджера глобальных; функция ядра «язык системы» для всех
умолчаний (1.9: `CheckContext.language=None` → системный; `tree.prose(language=None)`).

## 10. Строгий YAML
Читатель: отображения с отступами, вложенные отображения, блочные списки, блок-литерал `|`, комментарии, `---`;
скаляры — строка по умолчанию, `int`/`float`/`true`/`false` в явной форме; всё остальное — ошибка с позицией.
Писатель — для печати вызова, первого сообщения и деревьев. Парсер деревьев — вход `yaml` к той же структуре.

## 11. Перебор состояний
- Создание против асинхронного удаления тула — оба под `KernelLock`; `deleting` читается при создании.
- Число живых — проходом под замком; ожидающие «ноль» перепроверяют под замком.
- Удаление активности против финала — финал атомарен; отмена, долетевшая до завершившейся задачи, — пустая.
- Таймаут против удаления — тикер и обвязка в потоке цикла; причину ставит операция под замком.
- Постановка до цикла против сигнала «цикл запущен» — под замком.
- Скоуп актов — `contextvars`: в задачу копируется, в потоки — обёртками слоя `sync/`; антискоуп ядра снимается в
  `finally`.

## 12. Contract-тесты
По ТЗ 1.10 §3; тесты 1.7, создающие инструментальные активности, получают тул `dummy_tool` зарегистрированным в
опоре.
