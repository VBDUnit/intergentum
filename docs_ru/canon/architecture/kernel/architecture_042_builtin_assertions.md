<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# Архитектура — Канонические имена встроенных утверждений (042.1)

> **[🔧 FIX v19.3: новый файл, закрытие приоритетного долга `042` §8]** Каталог канонических английских имён встроенных утверждений ядра — соответствие русским формулировкам `concept_042` §«Встроенные утверждения». Именно этими именами деревья правил пишутся в файлах (роли, настройки) и сериализуются; имена — **API навсегда**, менять после выхода нельзя (мигрируют файлы всех пользователей). Русская формулировка рядом — связь с концепцией, не перевод для рантайма.

## 0. Конвенция именования

- **Неймспейс по типу аргумента**, через точку: `const` `any` `str` `str.norm` `msg` `chunk` `activity` `num` `dt` `bytes` `dict` `list` `bool` `assertion` `error` (`activity` — **[🔧 v26.128]**). Снейк-кейс, латиница; реестр хранит casefold (`042` §2).
- **Только позитивная форма.** Русские `[не]`-варианты отдельных имён не имеют: `[не]X` нормализуется парсером в `bool.not(X)` (`042` §4). Реализация инверсии внутри тела — отказ на ревью.
- **Параметры — не в имени.** Диапазоны, значения, «регистр [не]важен» (`case_sensitive`, дефолт — важен), «е=ё» (`yo_equals_ye`), единицы времени — аргументы узла.
- **Единые суффиксы-паттерны:** `*_in_range(min,max)` — диапазон включительно; `*_asserts(inner)` — «для X верно вложенное утверждение»; квантификаторы всегда тройкой `each_*` / `at_least_n_*` / `at_most_n_*` (n — параметр) — предсказуемо для LLM-автора дерева; трансформации-обёртки — «преобразуй и проверь вложенным» (`str.norm.*`, `list.sorted_asserts`, …).
- Пометка **(дубль)** — концепция описывает одно и то же дважды в разных секциях; утверждение одно, имя одно.

## 1. `const` — константы

| Имя | Параметры | Русская формулировка |
|---|---|---|
| `const.true` | — | Всегда верное утверждение |
| `const.false` | — | Всегда ложное утверждение |

## 2. `any` — аргументы любого типа

| Имя | Параметры | Русская формулировка |
|---|---|---|
| `any.value_in` | values, case_sensitive | Аргумент равен одному из значений (для «не равен ни одному» — `bool.not`) |
| `any.is_provided` | — | Аргумент задан (передан ли вообще) |

## 3. `str` — строки

| Имя | Параметры | Русская формулировка |
|---|---|---|
| `str.length_in_range` | min, max | Число символов в диапазоне |
| `str.token_count_in_range` | min, max | Примерное число токенов в диапазоне; синхронное (оценка строки — арифметика по символам) |
| `str.matches_wildcard` | pattern | Подходит под шаблон `*`/`?` (не регулярка) |
| `str.value_in` | values, case_sensitive, yo_equals_ye | Равен одному из значений (регистр/ё-е — параметры) |
| `str.with_replacements` | pairs, case_sensitive, inner | С произведёнными заменами верно вложенное **(дубль с `str.norm.mapped`)** |
| `str.each_word` | inner | Для каждого слова верно вложенное (слово = буквы/цифры/`_`) |
| `str.at_least_n_words` | n, inner | Не менее чем для n слов верно вложенное |
| `str.at_most_n_words` | n, inner | Не более чем для n слов верно вложенное |
| `str.starts_with` | prefix, case_sensitive | Начинается с |
| `str.ends_with` | suffix, case_sensitive | Оканчивается на |
| `str.contains` | fragment, case_sensitive | Содержит |
| `str.chars_only_from` | chars, case_sensitive | Содержит только эти символы |
| `str.contains_none_of_chars` | chars, case_sensitive | Не содержит ни одного из символов |
| `str.contains_any_of_chars` | chars, case_sensitive | Содержит хотя бы один из символов |
| `str.fragments_only_from` | fragments, case_sensitive | Содержит только эти фрагменты |
| `str.contains_none_of` | fragments, case_sensitive | Не содержит ни одного из фрагментов |
| `str.contains_any_of` | fragments, case_sensitive | Содержит хотя бы один из фрагментов |
| `str.is_prefix_of` | string, case_sensitive | Строка … должна начинаться с аргумента (аргумент — префикс) |
| `str.is_suffix_of` | string, case_sensitive | Строка … должна оканчиваться аргументом |
| `str.is_substring_of` | string, case_sensitive | Строка … должна содержать аргумент |
| `str.is_relative_path` | — | Является относительным путём |
| `str.is_absolute_path` | — | Является абсолютным путём |
| `str.is_valid_path` | — | Является валидным путём |
| `str.has_repeating_pattern` | min_repeats, max_repeats, min_pattern_len, max_pattern_len | Присутствует повторяющийся паттерн |
| `str.prefix_until_in` | marker, values, case_sensitive | Всё от начала до первого вхождения marker равно одному из значений |
| `str.suffix_from_last_in` | marker, values, case_sensitive | Конец от последнего вхождения marker равен одному из значений (проверка расширений: marker=`.`) |
| `str.split_each` | separators, inner | Разбить по разделителям: каждая подстрока удовлетворяет вложенному |
| `str.split_at_least_n` | separators, n, inner | …хотя бы n подстрок удовлетворяют |
| `str.split_none` | separators, inner | …ни одна подстрока не удовлетворяет |
| `str.split_nth_asserts` | separators, n, from_end, inner | …n-ная подстрока с начала/конца удовлетворяет |
| `str.numbers_as_list` | kind (int/float/any), inner | Все числа строки списком: для списка верно вложенное |
| `str.alternation_as_list` | inner | Разбить чередованием текст-число: для списка фрагментов верно вложенное |
| `str.slice_between` | start_marker, end_marker, inner | Фрагмент между … и …: верно вложенное |
| `str.slice_after` | anchors (список), start_marker, end_marker, inner | Найти якорь(и) последовательно, затем фрагмент от … до …: верно вложенное — **обобщает три формулировки концепции (0/1/2 якоря) одним утверждением** |
| `str.as_number` | inner | Строка является числом, и для числа верно вложенное |
| `str.as_yaml` | schema, inner | Строка — YAML (один документ; **[🔧 v26.179: решение владельца 03.11]** `schema` — схема разборщика ядра: `core`, `json`, `failsafe`, `yaml11`, `strict`, по умолчанию `core`; право задаёт ту схему, которой разбирает тело тула; незнакомая схема — стадия «параметры»: заглушка, при `strict` — ошибка загрузки дерева), и для разобранного значения верно вложенное; битый текст и потолки разбора — провал. Так право проверяет YAML-аргумент тула по смыслу (ключи словаря — `dict.each_key`), а не по тексту, который обходится записью в одну строку или кавычками **[🔧 v26.162: решение владельца 02.11, письмо сессии графов — `calculate.inputs`]** |

## 4. `str.norm` — нормализаторы (все — через универсальный алгоритм нормализации ядра)

| Имя | Параметры | Русская формулировка |
|---|---|---|
| `str.norm.cased` | mode (lower/upper), inner | Привести к регистру: верно вложенное **(дубль формулировки в основной str-секции)** |
| `str.norm.mapped` | pairs (дефолт Ё→Е, ё→е), inner | Замены символов по парам: верно вложенное |
| `str.norm.trimmed` | mode (leading/trailing/both), chars (дефолт пробелы/табы), inner | Удалить крайние символы набора: верно вложенное |
| `str.norm.deduped` | chars (дефолт пробелы/табы/кавычки), inner | Удалить повторяющиеся подряд символы: верно вложенное |
| `str.norm.layout_switched` | target (en/ru/opposite), inner | Сменить раскладку: верно вложенное |
| `str.norm.brackets_unified` | target (round/square/curly), inner | Заменить все виды скобок на один: верно вложенное |
| `str.norm.homoglyphs_unified` | target (cyrillic/latin), unify_punctuation (дефолт вкл), inner | Заменить визуально одинаковые буквы (и опц. пунктуацию): верно вложенное |
| `str.norm.remapped_by_pairs` | pairs, inner | Заменить символы согласно парам (типографика): верно вложенное |

## 5. `msg` — сообщения

| Имя | Параметры | Русская формулировка |
|---|---|---|
| `msg.has_chunks` | — | В сообщении есть чанки (нет — `bool.not`) |
| `msg.has_text_chunks` | — | Есть текстовые чанки |
| `msg.has_binary_chunks` | — | Есть бинарные чанки |
| `msg.chunk_count_in_range` | text_min, text_max, bin_min, bin_max | От … до … текстовых и от … до … бинарных |
| `msg.author_is` | name, case_sensitive | Автор сообщения — … |
| `msg.text_equals` | text, case_sensitive | Текст (конкатенация текстовых чанков) равен |
| `msg.timestamp_after` / `msg.timestamp_before` / `msg.timestamp_equals` | value | Временная метка позже/раньше/равна |
| `msg.younger_than` | n, unit (sec/min/hour/day) | Сообщение младше |
| `msg.older_than` | n, unit | Сообщение старше |
| `msg.has_meta_key` | key | В meta по ключу есть значение |
| `msg.meta_value_matches` | key, mode (equals/contains/starts_with/ends_with), value, case_sensitive | Значение meta по ключу … («не равно и не содержит» — композиция `bool.not`+`bool.at_least_n`, отдельного имени нет) |
| `msg.meta_equals` | value | Всё meta целиком как объект равно |
| `msg.each_chunk` | kind (text/binary/any), inner | Для всех чанков вида верно вложенное |
| `msg.at_least_n_chunks` | n, kind, inner | Не менее чем для n чанков верно |
| `msg.at_most_n_chunks` | n, kind, inner | Не более чем для n чанков верно |
| `msg.meta_asserts` | inner | Для meta сообщения верно вложенное (для словарей) |
| `msg.has_content` | — | Есть контент (бинарный >0 байт или текстовый >0 символов) |
| `msg.has_text_content` | — | Есть текстовый контент |
| `msg.has_binary_content` | — | Есть бинарный контент |
| `msg.has_text_chunk_containing` | text, case_sensitive, whole_word | Есть текстовый чанк, содержащий текст |
| `msg.flattened_text_contains` | text, case_sensitive, whole_word | Конкатенация текстовых (бинарные — заглушками) содержит подстроку |
| `msg.has_chunk_with_hint` | mode (equals/starts_with/ends_with/contains), value, case_sensitive | Есть чанк с подсказкой типа … |
| `msg.has_binary_chunk_with_magic` | min_len, magic | Есть бинарный чанк ≥ min_len байт с магическим префиксом |
| `msg.each_binary_chunk_with_magic` | min_len, magic, inner | Для всех таких чанков верно вложенное |
| `msg.at_least_n_binary_chunks_with_magic` | n, min_len, magic, inner | Не менее чем для n таких верно |
| `msg.at_most_n_binary_chunks_with_magic` | n, min_len, magic, inner | Не более чем для n таких верно |
| `msg.total_text_length_in_range` | min, max, excluded_chars | Суммарные символы текстовых чанков в диапазоне |
| `msg.total_token_count_in_range` | min, max, kind (text/binary/any) | Примерные суммарные токены в диапазоне (универсальная функция `043`) |
| `msg.total_binary_bytes_in_range` | min, max | Суммарные байты бинарных в диапазоне |
| `msg.total_bytes_in_range` | min, max | Примерные суммарные байты всех чанков (символ = 4 байта) |
| `msg.chunk_hints_only_from` | values, also_allow (none/text/binary), case_sensitive | Только чанки с подсказками из списка (плюс, опц., любые текстовые ИЛИ любые бинарные) — покрывает три формулировки концепции параметром |

## 6. `chunk` — чанки

| Имя | Параметры | Русская формулировка |
|---|---|---|
| `chunk.is_empty` | — | Чанк пуст |
| `chunk.is_text_with_length_in_range` | min, max | Текстовый, символов от-до |
| `chunk.is_binary_with_size_in_range` | min, max | Бинарный, байт от-до |
| `chunk.has_magic` | kind (text/binary/any), min_len, magic_variants | ≥ min_len байт, префикс равен одному из вариантов (быстрое определение формата) |
| `chunk.equals_text` | text, case_sensitive | Равен строке |
| `chunk.equals_bytes` | bytes | Равен набору байт |
| `chunk.size_in_range` | min, max, char_weight (дефолт 4) | Размер вне зависимости от типа |
| `chunk.token_count_in_range` | min, max, kind | Примерно токенов от-до |
| `chunk.text_asserts` | inner | Текстовый, и для содержимого верно вложенное |
| `chunk.binary_asserts` | inner | Бинарный, и для содержимого верно вложенное |
| `chunk.content_asserts` | inner_binary, inner_text | Если бинарный — верно первое, если текстовый — второе |
| `chunk.hint_asserts` | inner | Для строки-подсказки типа верно вложенное |
| `chunk.meta_asserts` | inner | Для meta чанка верно вложенное |
| `chunk.has_magic_or_hint` | kind, min_len, magic_variants, hint_values, case_sensitive | Магический префикс ИЛИ подсказка из списка |
| `chunk.each_asserts` | min, max, inner | **[🔧 v26.161: решение владельца 02.11]** Вложения аргумента тула — один чанк или набор (кортеж, список) чанков: их от min до max, каждый — чанк, и для каждого верно вложенное (один чанк — одно вложение; пустой набор — 0) |

## 7. `num` — числа

| Имя | Параметры | Русская формулировка |
|---|---|---|
| `num.is_number` | — | Аргумент — число |
| `num.is_integer` | — | Целое |
| `num.is_multiple_of` | divisor | Кратно |
| `num.in_range` | min, max | В диапазоне |
| `num.greater_than` / `num.less_than` / `num.greater_or_equal` / `num.less_or_equal` | value | Больше / меньше / ≥ / ≤ |
| `num.abs_equals` / `num.abs_greater_than` / `num.abs_less_than` / `num.abs_greater_or_equal` / `num.abs_less_or_equal` | value | Модуль … |
| `num.abs_asserts` | inner | Для модуля верно вложенное |
| `num.bit_length_in_range` | min, max | Занимаемые биты в диапазоне |
| `num.digits_as_list` | inner | Для списка цифр верно вложенное (для списков) |
| `num.is_infinity` | sign (plus/minus/any) | float: ±бесконечность |
| `num.is_nan` | — | float: NaN |
| `num.is_finite` | — | Не NaN и не ±бесконечность |
| `num.is_nan_or_infinity` | — | NaN или ±бесконечность |
| `num.is_finite_in_range` | min, max | Конечное число в диапазоне (отбрасывает NaN/inf и сразу диапазон) |

## 8. `dt` — дата и время

| Имя | Параметры | Русская формулировка |
|---|---|---|
| `dt.in_range` | from, to | Дата/время в диапазоне |
| `dt.weekday_in` | days | День недели — один из |
| `dt.day_asserts` / `dt.month_asserts` / `dt.year_asserts` / `dt.hour_asserts` / `dt.minute_asserts` / `dt.second_asserts` / `dt.week_of_year_asserts` | inner | Для дня/месяца/года/часа/минуты/секунды/номера недели верно вложенное (для чисел) |
| `dt.is_leap_year` | — | Год високосный |
| **[v26.50]** `dt.now_asserts` | inner | Для текущего системного времени (из контекста проверки) верно вложенное; времени в контексте нет → ошибка времени проверки |

## 9. `bytes` — наборы байт

| Имя | Параметры | Русская формулировка |
|---|---|---|
| `bytes.all_equal` | value | Все байты равны |
| `bytes.at_least_n_equal` | n, value | Хотя бы n байт равны |
| `bytes.length_in_range` | min, max | Количество байт в диапазоне |
| `bytes.starts_with` | sequence, offset (дефолт 0) | С позиции offset поэлементно равны последовательности |
| `bytes.ends_with` | sequence, offset_from_end (дефолт 0) | В конце с отступом поэлементно равны последовательности |
| `bytes.filled_with_from` | value, offset | С позиции до конца равны одному байту |
| `bytes.filled_with_until` | value, offset_from_end | От начала до позиции-с-конца равны одному байту |
| `bytes.sequence_count_in_range` | sequence, min, max | Последовательность встречается от-до раз |
| `bytes.has_magic` | min_len, magic_variants | ≥ min_len байт, префикс — один из вариантов |

## 10. `dict` — словари

| Имя | Параметры | Русская формулировка |
|---|---|---|
| `dict.size_in_range` | min, max | Число элементов в диапазоне |
| `dict.each_key` / `dict.at_least_n_keys` / `dict.no_key` | (n,) inner | Для каждого / хотя бы n / ни одного ключа верно вложенное |
| `dict.each_value` / `dict.at_least_n_values` / `dict.no_value` | (n,) inner | То же для значений |
| `dict.has_key` | key | Есть значение по ключу |
| `dict.value_asserts` | key, inner | Для значения по ключу верно вложенное |

## 11. `list` — списки

| Имя | Параметры | Русская формулировка |
|---|---|---|
| `list.size_in_range` | min, max | Число элементов в диапазоне |
| `list.each` / `list.at_least_n` / `list.none` | (n,) inner | Для каждого / хотя бы n / ни одного элемента верно вложенное |
| `list.nth_asserts` | n, from_end, inner | n-ный элемент с начала/конца удовлетворяет |
| `list.sum_asserts` | inner | Для суммы верно вложенное (списки чисел) |
| `list.mean_asserts` | inner | Для среднего арифметического **(«мат. ожидание» концепции — дубль, то же утверждение)** |
| `list.geometric_mean_asserts` | inner | Для среднего геометрического |
| `list.median_asserts` | inner | Для медианы |
| `list.variance_asserts` | inner | Для дисперсии |
| `list.sorted_asserts` | order (asc/desc), inner | Для отсортированного списка верно вложенное |
| `list.filtered_asserts` | filter_inner, inner | Для списка из элементов, прошедших фильтр-утверждение, верно вложенное |
| `list.concatenated_asserts` | inner | Для конкатенации строк списка верно вложенное (списки строк) |
| `list.flattened_asserts` | inner | Для конкатенации вложенных списков верно вложенное (списки списков) |

## 11а. `activity` — активности **[🔧 v26.128: решения архитектора 24.10 и 27.10]**

Аргумент — id активности (видимая форма строкой либо идентификатор). «Вызывающий» — активность, чей вызов проверяется (`CheckContext.caller`, `042` §5); нет его в контексте — ошибка проверки, не ложь (как у `dt.now_asserts`). Строка — не id активности — провал с причиной.

| Имя | Параметры | Русская формулировка |
|---|---|---|
| `activity.is_ancestor_of_caller` | across_rooms (дефолт false) | Активность — предок вызывающего по родословной (сам вызывающий — нет); `across_rooms` — и сквозь границы комнат этого мира |
| `activity.is_descendant_of_caller` | across_rooms (дефолт false) | Активность — потомок вызывающего по родословной (сам вызывающий — нет); `across_rooms` — и сквозь границы комнат этого мира |

Мёртвый предок остаётся предком: родословная хранит его карточку. Подтверждённое отсутствие живого потомка даёт провал с причиной «активности нет».

**Предок в другом мире** **[🔧 v26.129: решение архитектора 28.10; вариант (б) v26.128 отменён]**. Утверждение видит только свой мир: миры изолированы, и проверка прав за их пределы не ходит. Предок в другом мире утверждением «предок» не доказывается — проверка честно проваливается с причиной «активности нет в этом мире».

Оба утверждения синхронные и допускают исторический прогон. Родословная и состояние активности
читаются из выбранного источника через контекст проверки. Если в захваченной области нельзя
установить состояние нужной активности, возникает неопределённость (`042` §5). Утверждения
о ближайшем родителе и ближайшем подагенте регистрирует `basic_tools` (§11 архитектуры модуля).

| Имя | Параметры | Русская формулировка |
|---|---|---|
| `bool.not` | inner | Отрицание — **целевая форма нормализации всех `[не]`** (`042` §4) |
| `bool.all` | *inners | Все аргументы верны |
| `bool.none` | *inners | Ни один не верен |
| `bool.at_least_n` | n, *inners | Верен как минимум n |
| `bool.at_most_n` | n, *inners | Верен максимум n |

Константы без аргументов — `const.true`/`const.false` (§1), дубль формулировки в bool-секции концепции.

## 13. `assertion` — утверждения об утверждениях

| Имя | Параметры | Русская формулировка |
|---|---|---|
| `assertion.has_nested` | inner_ref | Утверждение содержит вложенные |
| `assertion.registered_by` | owner (module_name/kernel) | Зарегистрировано модулем/ядром |

## 14. `error` — утверждения-ошибки

| Имя | Параметры | Русская формулировка |
|---|---|---|
| `error.missing_assertion` | details | Заглушка ненайденного типа: при проверке **всегда исключение** (не false — чтобы `bool.not` не дал ложного успеха); ставится парсером (`042` §4) |
| `error.always_raise` | text | Всегда генерит исключение с текстом |

---

**Итого: ~150 канонических имён** (против ~130 формулировок концепции: тройки квантификаторов развёрнуты, дубли схлопнуты, `[не]`/регистр ушли в нормализацию и параметры). `sync_allowed` размечается при реализации тел (`042` §2); подавляющее большинство — чистые и мгновенные, кандидаты на «не sync»: `str.token_count_*`/`msg.total_token_count_*`/`chunk.token_count_*` (зовут функцию `043`) — решить при реализации. **[🔧 v26.53-z: РЕШЕНО механикой асинхронного вида (042 §cb — вердикт архитектора «у нас же есть асинхронные утверждения»)]**: токен-утверждения чанка и сообщения (`chunk.token_count_*`, `msg.total_token_count_*` — зовут функции токенов `043`, которые могут звать анализаторы) объявляются АСИНХРОННЫМ видом: `can_run_sync` отвечает true только при готовом кеше токенов чанка (`010` v26.51 — тогда ответ мгновенный из словаря), иначе честная проверка — вне локов; `str.token_count_in_range` — обычное синхронное: оценка строки — арифметика по символам, ждать нечего. Sync-контекст с непосчитанным кешем получает штатный отказ can_run_sync — принуждение `is_sync_allowed` в check работает по построению.
