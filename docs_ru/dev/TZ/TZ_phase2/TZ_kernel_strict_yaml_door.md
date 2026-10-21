<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# ТЗ: микрозаход ядра — дверь разбора строгого YAML для модулей

> Основание — канон v26.55, арх инференса §7.1: п.2 («парс YAML» сообщения-права → имя тула) и п.4 (вызовы полной пары — «разбором эталонного YAML парсером ядра `strict_yaml`»). Либы ядра модулям недоступны (линтер `kernel_lib_from_modules`, `040` §6.3), двери к парсеру нет — инференсу нечем исполнить канон. Своя копия парсера в модуле — дубль эталона (плашка п.18). Заход ядра (`area = "kernel"`).

## Что сделать

1. `Kernel.kernel_parse_strict_yaml_non_atomic(text) → tuple` — документы строгого YAML (`kernel.lib.strict_yaml.loads`); ошибка разбора — `ValueError` (`StrictYamlError` — его наследник, со строкой и колонкой); не строка — `TypeError`. Чистая, без замка — утилита 040 §6.3, по образцу `kernel_detect_text_encoding_non_atomic`.
2. Делегат `ModuleContext` (`@non_atomic_door`) и строка протокола.

## Тесты до кода

`tests/contract/kernel/tools_manager/test_strict_yaml_door.py`: печать вызова двери печати разбирается обратно в те же имя и аргументы (круг печать → разбор), несколько документов (нагрузка после `---`), битый текст — `ValueError`, дверь контекста есть.
