<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# Отчёт: заход ядра под канон v26.55 — печать вызова тула, потолок имени тула

ТЗ — `docs_ru/dev/TZ/TZ_phase2/TZ_kernel_v26_55_tool_call.md`; основание — канон v26.55 (арх 044 §5а, §2) и письмо головной сессии к нему.

## Сделано

1. **Печать вызова — одна, в `kernel/tools/printing.py`**: `format_tool_call` (текст), `call_chunks` (вложения в порядке печати), `split_payload`, `check_call`. Прежняя печать из `kernel/activities/model.py` убрана (не скопирована).
2. **Дверь для модулей** — `KernelToolManager.kernel_format_tool_call_non_atomic(tool_name, arguments, *, payload=None) → str`: чистая, без замка, секреты не заглушает; нагрузка внутри `arguments` — `TypeError` (у неё параметр `payload`). Делегат `ModuleContext` (`@non_atomic_door`) и строка протокола.
3. **Дверь печати в ленту** `kernel_add_tool_call_message_atomic` заглушает секреты по регистрации, затем печатает той же функцией (внутри ядра — либа напрямую: атомарная операция долгую по имени не зовёт). Первое сообщение инструментальной активности печатает нагрузку тоже ею.
4. **Потолок имени тула и алиаса — 64** (`MAX_TOOL_NAME_LENGTH`, гейт `check_tool_name`): обычная и упрощённая регистрация; на имена аргументов и переопределения таймаутов не распространяется.
5. **Реестры** обновлены (`update_registries`): глоссарий, табель ядра.
6. **Навыки**: `acts-manager` — строка про `proc.spawn` под общую блокировку актов (акт голый, `kernel_block_act_atomic`); `tools` §16 — новая дверь печати и потолок имени.

## Не сделано

Ничего из ТЗ. Заглушение секретов нагрузки тула высшего порядка в двери печати по регистрации тула нагрузки — как и прежде, не делается (нагрузку заглушает распознаватель при детекте, ядро — при записи корневой); поведение не менялось.

## Вопросы архитектору

Нет.

## Что нашёл в канонах

Ничего нового сверх письма головной сессии.

## Новые имена

`kernel_format_tool_call_non_atomic` (по канону), `kernel/tools/printing.py` (`format_tool_call`, `call_chunks`, `split_payload`, `check_call` — либа ядра, модулям не видна), `MAX_TOOL_NAME_LENGTH`, `gates.check_tool_name`.

## Тесты

Новые: `tests/contract/kernel/tools_manager/test_format_tool_call.py` (7), `test_registry.py::test_tool_name_and_alias_are_at_most_64_chars`; до кода — красные. Прогон: `tools_manager` 118, `data_units` 123, `modules_manager` 129 (в т. ч. полнота дверей контекста), `tests/unit` 143 — зелёные.

## Чеклист

Линтер — 0 нарушений (подсказка в `modules/bootstrap/handlers/lifecycle.py` — прежняя); SPDX — чисто; печать канона — совпадает; сторож — чужих областей не тронуто.
