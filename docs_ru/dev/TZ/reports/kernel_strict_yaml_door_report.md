<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# Отчёт: микрозаход ядра — дверь разбора строгого YAML

ТЗ — `docs_ru/dev/TZ/TZ_phase2/TZ_kernel_strict_yaml_door.md`.

## Сделано

`Kernel.kernel_parse_strict_yaml_non_atomic(text) → tuple` — документы строгого YAML парсером ядра (`kernel.lib.strict_yaml.loads`); делегат `ModuleContext` (`@non_atomic_door`), строка протокола; строка в навыке `tools` §16.

## Не сделано

Ничего.

## Вопросы архитектору

Дверь заведена без отдельного вердикта, на основании текста канона v26.55 (арх инференса §7.1 п.2 и п.4 требуют разбора парсером ядра, а модулю либа ядра недоступна). Если дверь не нужна — откат одним коммитом; инференсу тогда нужен другой путь к разбору прав и эталонных вызовов.

## Что нашёл в канонах

Канон называет парсер ядра, но не дверь к нему — дыра закрыта этим заходом.

## Новые имена

`kernel_parse_strict_yaml_non_atomic`.

## Тесты

`tests/contract/kernel/tools_manager/test_strict_yaml_door.py` (3; до кода — красные); `modules_manager` (полнота дверей контекста) — зелёный.
