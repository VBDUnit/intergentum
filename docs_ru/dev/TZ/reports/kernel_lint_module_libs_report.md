<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# Отчёт захода: линтер — отдельная область для либ модулей

ТЗ: `docs_ru/dev/TZ/TZ_phase2/TZ_kernel_lint_module_libs.md` (решение архитектора 19.10). Область захода — `tools`.

## Сделано

- Новая системная область `modules/lib` (`tools/lint/core.py`: `AREA_MODULE_LIBS`, `MODULE_AREAS`, `is_module_lib_rel`,
  свойство `FileUnit.lib_name`). Область — файлы `modules/<модуль>/lib/<либа>/**`; разметка внешней среды (папка,
  пометка файла, участки) и небезопасных модулей внутри либы работает как в модуле.
- Каждое правило области модулей получило явное решение (таблицы `APPLIES_TO_LIBS` / `MODULE_ONLY` в
  `tools/lint/rules_libs.py`; полноту держит contract-тест). Раскладка — по предложению ТЗ §2 п.2 без изменений;
  вопрос форматов решён по предложению ТЗ: `json_outside_protocol` и `base64_outside_protocol` на либах не действуют
  (константа `FOREIGN_FORMAT_AREAS` в `rules_imports.py`). `globals_segment_outside_acts` получило явный скоуп
  `(kernel, modules)` вместо общего `NO_WORLD_AREAS`, чтобы не расшириться на либы вместе с ним.
- Новое правило `lib_self_contained` (`tools/lint/rules_libs.py`): импорт `kernel`, `sync`, `modules` или своего
  пакета по абсолютному имени из либы — нарушение с объяснением (внутри системы пакет либы называется
  `modules.<модуль>.lib.<либа>`). `third_party_import` на собственном имени либы молчит — одна диагностика, не две.
- Реестр `LINT_RULES.md` (генератор `tools/registries/lint_rules.py`): строка области либ в «Узаконенных исключениях
  областей». Навык `linters` §4 и `tests/lint/README.md` — по одному месту руками.
- Тесты: `tests/lint/lib_self_contained/{bad,good}.py` + маршрут в `REL_BY_RULE`; `tests/lint/test_module_libs.py`
  на временном дереве (область, тишина правил модуля на либе и их срабатывание в модуле, доктрина на либе,
  полнота таблиц решения, самодостаточность, внешняя среда в либе, участок в файле либы, срез замера ТЗ §1).

## Не сделано

- Прогон на копии TyphonLight 3 (ТЗ §3, последний пункт): поставка в репозиторий ещё не положена — в
  `modules/*/lib/<либа>/` сейчас только `LIB.toml`. Вместо него — срез замера ТЗ §1 (поле `_items`, классы
  `MathModule`/`ReModule`/`Module`) как тест на временном дереве.

## Вердикт архитектора по вопросу границы области

- Исполнитель сначала взял областью либ только пакет внутри `lib/` (`modules/<модуль>/lib/<либа>/…`), потому что в
  `modules/basic_tools/lib/` лежал вспомогательный код модуля (импортирует ядро и состояние модуля). Вердикт
  архитектора: **`lib/**` целиком**, вспомогательные файлы переезжают. Переехали в корень модуля:
  `modules/basic_tools/{common,texts,wildcards}.py` (раскладка как у `forwarding`: `reflex.py`, `stub.py`).

## Что нашёл в канонах

- Противоречий нет. Текст навыка `modules` §3 («`lib/` — наши либы модуля») покрывает оба случая: пакет-либа и
  вспомогательные файлы модуля.

## Новые имена

`AREA_MODULE_LIBS`, `MODULE_AREAS`, `LIB_DIR`, `is_module_lib_rel`, `FileUnit.lib_name`, `FOREIGN_FORMAT_AREAS`,
`tools/lint/rules_libs.py` (`SYSTEM_PACKAGES`, `APPLIES_TO_LIBS`, `MODULE_ONLY`, `RULE_LIB_SELF_CONTAINED`),
правило `lib_self_contained`.

## Тесты

`python -m unittest tests.lint.*` — 41 тест зелёный; `python tools/lint/run.py` — 0 нарушений (967 файлов);
`python tools/add_license_headers.py --check`; `python tools/canon_guard.py check` и `guard` — зелёные.

## Чеклист

Маркер области `tools` на время захода, после сдачи возвращён на `modules` (2.6 часть II). Реестры обновлены
(`update_registries.py` заодно догнал `GLOSSARY.md`/`glossary.toml`: две давно снятые функции блокировки запуска
процессов).
