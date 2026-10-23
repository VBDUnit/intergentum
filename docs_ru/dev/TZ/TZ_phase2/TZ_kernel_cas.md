<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# ТЗ: микрозаход ядра — лента как живой объект; семейство «сравнить поколение и изменить» (`cas_`)

> Основание — решения архитектора 23.10 по ходу захода 2.5 (модуль ролей). Нашли класс гонки: тул, который будит
> потомка и завершается, не дожидаясь его (`create_agent`, `run_in_background`), отвечает возвращаемым значением;
> ядро пишет его финалом последним, и ответ потомка, успевший прийти в окно, теряется (пересылка отдаёт только
> последнее сообщение). Чинить — не «оставить известной гонкой» (фундамент должен быть надёжным), а дать модулям
> общую операцию над лентой «добавить, только если лента не менялась» и закрепить практику. Решено:
> 1. **Лента — честный живой объект** (вариант А): `activity.feed`, у неё свои методы и своё поколение.
> 2. **Семейство `cas_`**: отдельные двери и методы, не необязательный параметр; ожидаемое поколение — **первым
>    аргументом**; поколение — **того объекта, который меняешь** (меняешь ленту — поколение ленты, сообщение —
>    поколение сообщения). Правило — для дверей ядра и для методов живых сущностей.
> 3. Существующие проверки поколением (`expected_generation=`) переезжают в `cas_`; у прежних функций параметра нет.
> 4. Удаление сообщения — в двух формах: «если лента не менялась» и «если сообщение не менялось».
> 5. `compare_exchange_*` (сравнение по **содержимому**) остаётся со своим именем: префикс `cas_` — строго проверка
>    поколением.
>
> Заход ядра (`area = "kernel"`), тесты до кода, ядро — отдельными коммитами; модули — после, своими коммитами.

## 0. Что прочитать

Навыки `general-coding`, `kernel`, `data-units`, `kernel-lock`; арх 000 (конвенции имён), 005 (`MutableObject`), 010
§6–§7, 040 §3.0–§3.2 и §1.2 (`ModuleContext`); код `kernel/entities/{activity,feed,message,base}.py`,
`kernel/activities/manager.py` (`_expect_generation`, `_add`, `_change`), `kernel/modules/{context,protocol,doors}.py`,
`tests/contract/kernel/data_units/test_expected_generation.py`, линтеры `tools/lint/rules_*.py` (`entity_method_postfix`,
постфиксы дверей).

## 1. Что уже есть и переиспользуется

- Поколение = `change_counter` (`MutableObject`). Лента подписана на свои сообщения **контейнерным ребром**: её счётчик
  растёт и от вставки/удаления, и от любой правки любого её сообщения (чанки, мета). Это то, что нужно CAS ленты:
  «пересылка заполнила слот ребёнка» сдвигает поколение ленты.
- Сверка под замком до «перед» — `_expect_generation` менеджера активностей (заход 2.6 часть I): несовпадение —
  ничего не тронуто, событий нет. Реализация остаётся одной; меняется только поверхность.
- Двери контекста модуля — семейство `@atomic_door` (`kernel/modules/doors.py`), полнота — contract-тест
  `KERNEL_ONLY_DOORS` / `CONTEXT_SHAPED_DOORS`.

## 2. Лента — живой объект

- `Activity.feed` (свойство) → живая лента. Комната и её корневая делят **один** объект `Feed`, а событие ленты несёт
  тот идентификатор, через который обратились (арх 010, вердикт 1.7). Поэтому `activity.feed` отдаёт **вид ленты**,
  привязанный к активности, через которую её взяли: два вида над одним `Feed`, поколение у них общее (поколение
  ленты). Хранилище (`Feed` с `_insert`/`_remove`) по-прежнему внутреннее; наружу — только вид с методами-делегатами.
- Методы ленты переезжают с `Activity` на вид ленты; имена прежние, кроме тех, где слово `feed` в имени метода ленты
  лишнее (`add_message_atomic`, `insert_message_after_atomic`, `insert_message_at_atomic`,
  `remove_message_atomic`, `replace_message_content_atomic`, `replace_or_add_message_atomic`,
  `replace_feed_range_atomic` → `replace_range_atomic`, `replace_messages_by_meta_atomic`,
  `replace_messages_by_indexes_atomic`, `get_message_atomic`, `get_message_at_atomic`, `messages_non_atomic`,
  `snapshot_non_atomic` (было `feed_snapshot_non_atomic`), `length_atomic` (было `feed_length_atomic`),
  `generations_atomic` (было `feed_generations_atomic`), `find_messages_atomic`, `find_messages_iterative_non_atomic`,
  `generation_atomic`). У `Activity` их больше нет (DRY: одна дверь объектом, одна — по id).
- У `Activity` остаётся своё: мета, родословная, дети, живой эмиттер, верхняя комната, создание дочерних, удаление,
  поиск вверх по родословной (`find_in_lineage_atomic`, `find_message_ascending_atomic`,
  `collect_messages_ascending_atomic` — это поиск по нескольким лентам, не по одной).
- `Activity.generation_atomic()` сейчас отдаёт поколение **ленты** — имя врёт. Снимается; поколение ленты —
  `activity.feed.generation_atomic()`. Дверь по id: `kernel_get_generation_atomic(target)` для активности тоже отдаёт
  ленту — переименование в `kernel_get_feed_generation_atomic(activity_id)`; для сообщения —
  `kernel_get_message_generation_atomic(activity_id, message_id)` либо `message.generation_atomic()`. Универсальную
  `kernel_get_generation_atomic` снять (вопрос В2).
- Двери ядра по id (`kernel_add_message_atomic(activity_id, …)` и т.д.) **не меняются**.

## 3. Семейство `cas_`

**Правило имени (в арх 000 рядом с постфиксами).** Дверь ядра — `kernel_cas_<операция>_<класс>`, метод живой
сущности — `cas_<операция>_<класс>`. Первый параметр — `expected_generation`: поколение того объекта, который
операция меняет. Сверка — под замком ядра до события «перед»; несовпадение — ничего не меняется, событий нет. CAS без
повтора бесполезен: цикл «прочитал → решил → CAS → не вышло — перечитал» пишет вызывающий (`modules`, `tools`).

**Исход (вопрос В1).** Рекомендация — `CasOutcome(applied, result, generation)`: `applied` — применено ли;
`result` — то, что вернула бы обычная дверь (id, вынутое сообщение, чанк…), при неприменении — `None`; `generation`
— поколение объекта после операции (при отказе — текущее: повтор без лишнего чтения). `bool(outcome) == applied`,
поэтому `if kernel_cas_…(…): break` читается как задумано. Исключение `MessageGenerationMismatchError` снимается: отказ
CAS — штатный исход, не ошибка.

**Лента** (ожидается поколение ленты; двери по id + методы вида ленты):

| дверь ядра | метод ленты |
|---|---|
| `kernel_cas_add_message_atomic(expected, activity_id, message)` | `feed.cas_add_message_atomic(expected, message)` |
| `kernel_cas_insert_message_after_atomic(expected, activity_id, anchor_id, message)` | `feed.cas_insert_message_after_atomic(…)` |
| `kernel_cas_insert_message_at_atomic(expected, activity_id, index, message)` | `feed.cas_insert_message_at_atomic(…)` |
| `kernel_cas_remove_message_atomic(expected, activity_id, message_id)` | `feed.cas_remove_message_atomic(…)` |
| `kernel_cas_replace_messages_by_indexes_atomic(expected, activity_id, start, count, new)` | `feed.cas_replace_messages_by_indexes_atomic(…)` |
| `kernel_cas_replace_feed_range_atomic(expected, activity_id, from_id, to_id, new)` | `feed.cas_replace_range_atomic(…)` |
| `kernel_cas_replace_messages_by_meta_atomic(expected, activity_id, key, new, …)` | `feed.cas_replace_messages_by_meta_atomic(…)` |

**Сообщение** (ожидается поколение сообщения; переезд нынешних `expected_generation=`):

| дверь ядра | метод сообщения |
|---|---|
| — (вопрос В3) | `message.cas_remove_atomic(expected)` |
| `kernel_cas_change_message_meta_atomic(expected, activity_id, message_id, mutation)` | (мета — через `Meta`; см. В4) |
| `kernel_cas_append_chunk_atomic(expected, activity_id, message_id, chunk, *, concatenate=False)` | `message.cas_append_chunk_atomic(expected, chunk, …)` |
| `kernel_cas_concatenate_text_chunks_atomic(expected, activity_id, message_id)` | `message.cas_concatenate_text_chunks_atomic(expected)` |
| `kernel_cas_insert_chunk_at_atomic(expected, activity_id, message_id, index, chunk)` | `message.cas_insert_chunk_at_atomic(expected, index, chunk)` |
| `kernel_cas_remove_chunk_atomic(expected, activity_id, message_id, index)` | `message.cas_remove_chunk_atomic(expected, index)` |
| `kernel_cas_attach_chunk_by_id_atomic(expected, activity_id, message_id, chunk_id, position=None)` | `message.cas_attach_chunk_by_id_atomic(…)` |
| `kernel_cas_replace_message_content_atomic(expected, activity_id, message_id, source, meta_mode)` | `message.cas_replace_content_atomic(expected, source, meta_mode)` |

У прежних дверей и методов параметра `expected_generation` нет.

**События.** CAS-дверь — та же операция, что обычная: те же производные события «перед/после» (имена — по шаблону
`before_kernel_cas_<op>_<класс>`/`after_…` автоматически, либо общие с обычной дверью — вопрос В5), те же наборы
`MESSAGE_ADDED_EVENTS` / `MESSAGE_CHANGED_EVENTS`; `feed_changes` разбирает без правок.

**Двери контекста модуля** — по одной на каждую новую дверь (`@atomic_door`), протокол `ModuleContextProtocol`.

## 4. Линтер

- Функция `kernel_cas_*` в `kernel/` и метод `cas_*` у сущностей: первый параметр (после `self`) — `expected_generation`;
  иначе отказ.
- Параметр `expected_generation` у функции или метода без `cas_` в имени — отказ.
- Источник правила — арх 000 (правка канона).

## 5. Тесты до кода

`tests/contract/kernel/data_units/test_cas.py` (заменяет `test_expected_generation.py`):
- каждая дверь ленты и сообщения: совпало — применено, `CasOutcome.applied`, поколение сдвинулось, пара событий;
  не совпало — ничего, событий нет, `generation` — текущее; `bool(outcome)`;
- поколение ленты двигает и правка сообщения в ней (мета, чанк) — CAS ленты после такой правки отказывает;
- обе формы удаления: «лента не менялась» отказывает при правке соседнего сообщения, «сообщение не менялось» — нет;
- вид ленты: `room.feed` и `root.feed` — одно поколение, событие несёт id того, через кого обратились;
- цикл «перечитал → CAS» из двух потоков над одной лентой — оба добавления дошли, порядок — честный;
- прежние двери без `expected_generation` (параметра нет — `TypeError`);
- двери контекста: полнота (contract `KERNEL_ONLY_DOORS`), класс `_atomic`.
Линтер: `tests/lint/<id>/bad.py` и `good.py` на оба правила.

## 6. После мини-захода — модули (отдельными коммитами, область `modules`)

- Переезд вызовов на `activity.feed.…` (модули — 11 мест, тесты — 34) и `basic_tools/tools/feed.py` на `cas_`.
- `create_agent` (роли): «агент создан» — в свою ленту **до** задачи ребёнку, тело завершается без значения.
- `run_in_background` (базовые тулы): цикл «слот ребёнка пуст? → `feed.cas_add_message_atomic` ответа; отказ —
  перечитать; слот заполнен — не писать».
- Трассы обоих «шустрых» случаев — детерминированно, воротами теста.
- Навык `tools`: правило «тул, который будит потомка и не ждёт его, не отвечает возвращаемым значением: ответ — в
  ленту до пробуждения, иначе — `cas_`-добавлением в цикле».

## 7. Правки канона и навыков (вносит архитектор; список — в отчёте)

Арх 000 — правило имени `cas_`; арх 010 §7 и 040 §3 — лента как живой объект (вид ленты), снятие универсального
«дай поколение»; навык `data-units` — «`Feed` приватен» → «хранилище приватно, наружу — вид ленты», аттрактор
«отдать `Feed` наружу» уточнить; навыки `kernel`, `tools`, `modules` — семейство `cas_` и практика цикла.

## 8. Вопросы до кода

**Вердикты архитектора 23.10:** В1 — `CasOutcome` с `bool`; В2 — универсальная «дай поколение» снимается, две явные;
В3 — по id двери нет, только `message.cas_remove_atomic` (внутренняя операция менеджера — не дверь контекста); В4 —
только дверь ядра, «но это должно оборачивать `compare_exchange` самой меты» (уточняется до кода этой двери); В5 —
свои производные события, в наборы `MESSAGE_ADDED_EVENTS` / `MESSAGE_CHANGED_EVENTS`.

- **В1. Исход CAS.** `CasOutcome(applied, result, generation)` с `bool` (рекомендация) — или `None`/`False` при отказе
  (теряется текущее поколение и неоднозначно у дверей, чей обычный результат бывает `None`) — или исключение, как
  сейчас (цикл на исключениях, противоречит «отказ — штатный исход»).
- **В2. Универсальное «дай поколение».** Снять `kernel_get_generation_atomic(target)` в пользу двух явных
  (`…_feed_generation_…`, `…_message_generation_…`) — рекомендация: имя называет объект, — или оставить
  универсальную и поправить её смысл для активности.
- **В3. Имя двери «удалить сообщение, если оно не менялось» по id.** Форма «если лента не менялась» —
  `kernel_cas_remove_message_atomic` (меняется лента — её поколение). Форма «если сообщение не менялось» объектом —
  `message.cas_remove_atomic(expected)` — однозначна, а по id нужно другое имя. Варианты: (а)
  `kernel_cas_remove_unchanged_message_atomic`; (б) двери по id нет — только метод сообщения (модуль, у которого есть
  id, берёт сообщение `kernel_get_message_atomic` и зовёт метод). Рекомендация — (б): меньше дверей, а держать
  поколение сообщения без самого сообщения на руках модулю незачем.
- **В4. Мета сообщения.** `kernel_cas_change_message_meta_atomic` — дверь есть; у живого объекта мета — структура
  данных (`Meta`, методы без постфиксов), CAS-метода у `Meta` по поколению сейчас нет. Рекомендация: только дверь
  ядра, метод у `Meta` — не заводить (у меты есть свой `compare_exchange` по значению ключа).
- **В5. События CAS-дверей.** Свои производные (`before_kernel_cas_add_message_atomic`) — честно по шаблону 050, но
  подписчикам «добавлено сообщение» придётся подписаться на обе; или общие с обычной дверью (рекомендация: наборы
  `MESSAGE_ADDED_EVENTS`/`MESSAGE_CHANGED_EVENTS` уже собирают все двери, подписчики живут наборами — свои
  производные события, в наборы добавляются).
