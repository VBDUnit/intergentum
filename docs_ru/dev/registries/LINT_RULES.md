# Реестр правил линтеров (генерируется `tools/registries/lint_rules.py`; руками не править)

Правил: 29. Каждое — с парой файлов `tests/lint/<id>/bad.py` и `good.py`: `bad` обязан сработать ровно на помеченных строках, `good` — промолчать.

| Правило | Области | Источник канона | Что запрещает |
|---|---|---|---|
| `anonymous_entity_body` | `modules/`, `kernel/` | architecture_041_external_acts §2 (тело акта: __closure__ пуст, co_freevars пуст) | лямбда как тело регистрируемой сущности: у неё нет имени для трассы и оповещений, она не тестируется отдельно, а тело акта с замыканием ещё и отвергается гейтом регистрации |
| `async_postfix_def` | `kernel/`, `kernel/acts/builtin/` | architecture_000_overview §«постфиксная реформа» | _async обязана быть async def, остальные классы — обычными def |
| `atomic_no_await` | `kernel/`, `kernel/acts/builtin/` | architecture_040_kernel §2 (декоратор atomic_operation; З-10) | await под локом ядра: атомарная операция — микросекунды без ожиданий, весь мир стоит |
| `atomic_no_callable_param` | `kernel/`, `kernel/acts/builtin/` | reglament_dev_00_general §5.7 | вызов callable-параметра в атомарной: под локом исполняется чужой код неизвестной длительности |
| `atomic_no_slow_call` | `kernel/`, `kernel/acts/builtin/` | architecture_000_overview TODO «линтер вызовов по контекстам» | атомарная зовёт долгую (_async / _non_atomic / _long_atomic): класс читается из имени, вызов запрещён |
| `atomic_no_yield` | `kernel/`, `kernel/acts/builtin/` | architecture_040_kernel §2 (декоратор atomic_operation; З-10) | генератор из атомарной: тело продолжится вне лока, атомарность перестанет существовать |
| `bare_thread_primitives` | `kernel/`, `kernel/acts/builtin/`, `modules/` | architecture_006_sync_primitives §6а (голые примитивы запрещены — линтер бьёт по импортам) | голый примитив многопоточности: потоки и ожидания — только обёртками слоя 006, иначе поток стартует с пустым контекстом и белый список ядра видит «чистые» флаги |
| `base64_outside_protocol` | `sync/`, `kernel/`, `kernel/acts/builtin/`, `modules/` | discipline_plate п.5 (сериализация одна, своя, бинарная — 078) | base64 вне границы чужого протокола: внутри системы байты живут байтами, кодировать их в текст незачем; на чужой границе (data-URI, inline-данные MCP и HTTP) он неизбежен — и только там |
| `cross_module_import` | `modules/`, `kernel/`, `kernel/acts/builtin/`, `sync/` | architecture_060_modules / discipline_plate п.3 (ядро не зависит от модулей; модуль — через ctx) | прямой импорт чужого модуля: ядро не зависит от модулей никогда, а модуль ходит к соседу только публичной функцией по обязательной процедуре (загружен? есть? сигнатура?) |
| `dynamic_regex` | `sync/`, `kernel/`, `kernel/acts/builtin/`, `modules/` | discipline_plate п.5 (re — только статичные шаблоны из кода; остальное — TyphonRegex) | регекс по нелитеральному шаблону: шаблон от агента или извне идёт в TyphonRegex, не в re |
| `entity_method_postfix` | `kernel/`, `kernel/acts/builtin/` | architecture_000_overview §«Контракт модуль ↔ ядро» (живые объекты; вердикт 1.7: методы сущностей носят класс операции) | публичный метод живой сущности ядра без классового постфикса: метод объекта — операция ядра, класс читается из имени; чтение неизменяемого поля — свойство |
| `event_derived_from_operation` | `kernel/`, `kernel/acts/builtin/`, `modules/` | architecture_050_events §2 (вердикт v26.53-lm: правило имён и скоупа) + events_catalog_scopes | производное событие от несуществующей операции ядра: пара before_/after_ выводится из имени мутирующей операции, а не сочиняется |
| `event_exists_in_registry` | `kernel/`, `kernel/acts/builtin/`, `modules/` | architecture_050_events §2 (вердикт v26.53-lm: правило имён и скоупа) + events_catalog_scopes | событие, которого нет в реестре имён: подписка или эмит по выдуманному имени не сработает никогда и молча — имя берётся из глоссария, а не из памяти |
| `event_name_postfix` | `kernel/`, `kernel/acts/builtin/`, `modules/` | architecture_050_events §2 (вердикт v26.53-lm: правило имён и скоупа) + events_catalog_scopes | имя события без постфикса скоупа: по постфиксу выбирается эмит (kernel_emit_atomic / kernel_emit_non_atomic) |
| `event_scope_match` | `kernel/`, `kernel/acts/builtin/`, `modules/` | architecture_050_events §2 (вердикт v26.53-lm: правило имён и скоупа) + events_catalog_scopes | постфикс события не совпадает с классом эмита: kernel_emit_atomic принимает только _atomic/_long_atomic, kernel_emit_non_atomic — только _non_atomic/_async |
| `forbidden_serializer` | `sync/`, `kernel/`, `kernel/acts/builtin/`, `modules/` | discipline_plate п.5 (сериализация одна, своя, бинарная — 078) | чужая сериализация: внутри системы одна — своя бинарная 078; байты в ней живут байтами |
| `globals_segment_outside_acts` | `kernel/`, `modules/` | globals-manager §1 догма 1 / architecture_040_kernel §5.2 (глобальные — только актами global.var.*) | сегмент глобальных переменных мимо актов: разделяемая память — внешняя среда; читать, писать, создавать и удалять переменные — только актами global.var.* (обёртки kernel_global_* зовут их же) |
| `json_outside_protocol` | `sync/`, `kernel/`, `kernel/acts/builtin/`, `modules/` | discipline_plate п.5 (сериализация одна, своя, бинарная — 078) | json вне границы чужого протокола: JSON живёт только там, где его требует чужая сторона (конфиги и конверты MCP, HTTP-API провайдеров, текст вызовов тулов от модели); внутри системы — 078 |
| `kernel_class_prefix_outside_kernel` | `modules/`, `sync/` | architecture_000_overview §«конвенции имён» (п.1, FIX v10.3) | класс с префиксом Kernel вне ядра: префикс — привилегия ядра, по нему видно критическую подсистему |
| `kernel_function_postfix` | `kernel/`, `kernel/acts/builtin/` | architecture_000_overview §«постфиксная реформа» | функция ядра без классового постфикса: имя обязано нести _atomic / _long_atomic / _non_atomic / _async |
| `kernel_prefix_outside_kernel` | `modules/`, `sync/` | architecture_000_overview §«конвенции имён» (п.1, FIX v10.3) | префикс kernel_ вне ядра: по нему отличают функции микроядра от тулов и публичных функций |
| `license_header` | `sync/`, `kernel/`, `kernel/acts/builtin/`, `modules/`, `tools/`, `tests/` | CLAUDE.md «Перед сдачей» + tools/license_header.toml | файл кода без заголовка лицензии; дописать: python tools/add_license_headers.py (линтер не чинит) |
| `module_protocol_in_main` | `modules/` | навык modules §4 (восемь функций протокола) | функция протокола вне main.py: ядро ищет восемь функций по имени именно там |
| `module_registration_in_main` | `modules/` | навык modules §3 (раскладка: main.py — только протокол и регистрации) | регистрация вне main.py: init должен читаться как оглавление модуля, а снятие в unload — быть зеркальным; подпапки держат тела и дескрипторы, сбор их списком — импорт, а шаги init (по шагу на вид сущности) живут в том же main.py |
| `module_wrapper_class` | `modules/` | навык modules п.1 (модуль — питоновский модуль, классов-обёрток нет) | класс-обёртка модуля: модуль — питоновский модуль буквально, наследовать и оборачивать нечего |
| `outside_world_outside_acts` | `kernel/`, `modules/` | concept_041_external_acts / discipline_plate п.6 (внешний мир — только актами) | внешний мир напрямую: файл, сеть, процесс, время, окружение и случайность — только актами внешнего взаимодействия, иначе нет ни надзора, ни трассы, ни снимков |
| `postfix_decorator_match` | `kernel/`, `kernel/acts/builtin/` | architecture_040_kernel §2 (декоратор atomic_operation; З-10) | постфикс и декоратор расходятся: лок берёт декоратор, а не руки — одна точка правды |
| `print_or_logging` | `sync/`, `kernel/`, `kernel/acts/builtin/`, `modules/` | discipline_plate п.8 (оповещения ядра вместо print/логов; логгера в системе нет) | print или logging в коде системы: логгера в системе нет, есть оповещения ядра с кодом |
| `third_party_import` | `sync/`, `kernel/`, `kernel/acts/builtin/`, `modules/`, `tools/`, `tests/` | architecture_060_modules §«зависимости» (сторонних пакетов не бывает) | сторонний импорт: зависимостей у системы ровно ноль — либа своя или её нет |

## Узаконенные исключения областей

- `sync/` не подпадает под правило «внешний мир только актами» (`outside_world_outside_acts`) и под запрет голых примитивов потоков: слой примитивов синхронизации стоит НИЖЕ актов и обязан сам звать `time.monotonic/sleep`, `os.kill`, `/proc`, `fcntl`/`msvcrt` (кванты ожидания, живость pid, файловый замок). Ревизия захода 1.1 фазы 1, п. A.6.
- `kernel/acts/builtin/` — тела встроенных актов ядра: единственная дверь ядра во внешний мир.
- `kernel/entities/identifiers.py` — `base64` разрешён: кастомный хвост идентификатора хранится в base64url (арх 005 «Кастомный хвост идентификатора»); это алфавит имени, не сериализация данных. Вердикт архитектора по ревизии захода 1.2. JSON там по-прежнему запрещён.

## Чего линтер не ловит (остаётся ревью)

- Содержательные протечки: менеджер, знающий поведение конкретного тула или модуля, — видно только чтением, кроме случаев вида `if name == "create_agent"` в `kernel/`.
- Честность паспортов эффекторов (`lossy`, `cost`), качество описаний тулов, проза утверждений.
- Имена событий против реестра типов и глоссария: реестра ещё не существует — правило `event_name_postfix` проверяет пока только форму имени, не его наличие в каталоге.
- Тело акта с замыканием: по тексту ловится лямбда и вложенная функция в регистрации (`anonymous_entity_body`); полноценная проверка `__closure__` — гейт регистрации в рантайме.
