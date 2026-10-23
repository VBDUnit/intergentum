<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->

# Отчёт захода: модуль net, этап Э0 — двери ядра: генератор случайности и кодеки base-N

Ветка `modules_2`, коммит `3ab387b6`, маркер `area = "kernel"`, `tz = "kernel_random_base_doors"`. Основание —
ТЗ модуля `net`, §4 (двери ядра — по приказу архитектора, отдельным коммитом). Отчёт по модулю — `module_net_report.md`.

## Сделано
- `kernel/kernel.py` — `kernel_random_bytes_atomic(count)` (0…65 536), `kernel_random_below_atomic(bound)`,
  `kernel_random_float_atomic()` (53 бита × 2⁻⁵³) поверх `process_random()`; `@atomic_operation`. Двери base-N:
  `kernel_encode_base_non_atomic`, `kernel_decode_base_non_atomic`, `kernel_create_base_encoder_non_atomic`,
  `kernel_create_base_decoder_non_atomic`.
- `kernel/modules/context.py`, `kernel/modules/protocol.py` — делегаты (`@atomic_door` / `@non_atomic_door`) и строки
  протокола.
- `kernel/lib/base_codecs.py` — схемы base16 / base32 / base32hex / base64 / base64url / base85 / ascii85. Кодирование
  — stdlib. Проверка алфавита — `bytes.translate` (C), позиция — только у найденной ошибки. Ошибки
  `BaseDecodeError(ValueError)` с `kind` (`alphabet` / `padding` / `length` / `range` / `framing` / `state`) и
  `position`. Потоковые `BaseEncoder` / `BaseDecoder` (`feed` / `finish`), байт в байт с разовым вызовом. Потолки
  `MAX_INPUT` / `MAX_OUTPUT` (256 МБ: ×10 к честному вложению письма 25 МБ) — до работы, `BaseLimitError`.
- `tools/lint/rules_imports.py` — строка `kernel/lib/base_codecs.py` в таблице base64 (адрес 040 §6.3).
- Реестры (`update_registries`), `kernel_table.toml` (перечень ядра).

## Не сделано
- Перевод старых мест ядра со stdlib `base64` на либу (`identifiers.py`, `transport/text_protocol.py`,
  `tools/manager.py`, `lib/tokens.py`) — намеренно нет («улучшить заодно» запрещено); кандидаты на отдельный заход.
- Паузы повторов инференса — на дверь случайности переедут в Э4 (это область модулей).

## Вопросы архитектору
нет

## Что нашёл в канонах
- `GLOSSARY.md` / `glossary.toml` в `main` отставали от канона (`kernel_cas_*`, `kernel_dump_strict_yaml_non_atomic`,
  `kernel_get_template_data_names_non_atomic`, утверждения `binary.*`, `file.*` …): генератор подтянул их в этот коммит
  вместе с моими именами. Это не мои правки — реестр генерируемый.
- `kernel_dump_strict_yaml_non_atomic` есть в каноне (040 §6.3, v26.81), а в коде ядра его нет (на `main`).

## Новые имена
- Двери: `kernel_random_bytes_atomic`, `kernel_random_below_atomic`, `kernel_random_float_atomic`,
  `kernel_encode_base_non_atomic`, `kernel_decode_base_non_atomic`, `kernel_create_base_encoder_non_atomic`,
  `kernel_create_base_decoder_non_atomic` — по ТЗ §4.
- Либа `kernel/lib/base_codecs.py`: `encode`, `decode`, `create_encoder`, `create_decoder`, `BaseEncoder`,
  `BaseDecoder`, `BaseDecodeError`, `BaseLimitError`, `SCHEMES`, `MAX_INPUT`, `MAX_OUTPUT`.
- Константы `RANDOM_BYTES_MAX`, `_FLOAT_STEP` в `kernel/kernel.py`.
- Параметры кодеков — по API архивной библиотеки владельца; два своих: `padding` (набивка `=`: при кодировании ставить,
  при разборе требовать) и `lower` (строчный base16). Умолчание `validate=True` у base64 (а не `False`, как в stdlib и
  архиволибе): молчаливое отбрасывание мусора — молчаливая порча; нестрогий режим — явным параметром.

## Готовые механизмы
- Взято готовым: процессный генератор `kernel/entities/random.py` (`process_random`, `next_bytes`, `next_below`,
  `next_u64`); stdlib `base64` / `binascii`; из архивной библиотеки владельца — устройство потоковых кодеков, виды
  ошибок, разбор групп base85 / ascii85 (переписано под stdlib, своих циклов кодирования нет), набор параметров, часть
  тестов. Сама архивная библиотека в репозиторий не входит.
- Заведено новым: либа `base_codecs` — в ядре кодеков base-N не было (греп `kernel/`, `MECHANISMS.md`: только прямой
  stdlib в четырёх файлах).
- Внутренняя защита: оценка результата по длине входа до работы и потолки; «организма» в ядре нет (по слову владельца).

## Тесты
- `tests/unit/kernel/test_lib_base_codecs.py` — 24 теста: все схемы и длины 0…39, 63…1000 байт в байт со stdlib;
  RFC 4648 §10; флаги (`altchars`, `pad`, `adobe`, `wrapcol` против stdlib, `foldspaces`, `casefold`, `map01`,
  `validate=False`); ошибки с видом и позицией; поток ⇔ разовый на случайных разрезах (вкл. пустые порции), шапка без
  хвоста, позиции в координатах потока, данные после набивки, `~>` через границу порций; потолки до работы.
- `tests/contract/kernel/text_render_and_fs/test_utility_doors.py` — 6 тестов: типы и диапазоны случайности, неверные
  аргументы, зов из-под флага синхронного обработчика, двери base-N и их ошибки, двери у контекста и протокола.
- Прогон: contract ядра — 2112 OK; unit — 167 OK; линтер — 53 OK. Линтер репозитория — 0 нарушений (3 старые подсказки
  не мои).

## Чеклист (`general-coding` §10, навык `kernel` §16)
1. Линтеры — ✓ 0 нарушений. 2. Contract и unit — ✓. 3. Имена — по ТЗ и коду ✓. 4. Нет `print`/`logging`/`re` от
агента/времени мимо актов ✓. 5. Голых примитивов потоков нет ✓. 6. Коллекции — не заводились ✓. 7. Callable в `_atomic`
не исполняется ✓. 8. Константы с физикой ✓. 9. Диф — ядро, оснастка линтера, реестры; канон не тронут ✓ (сторож:
«чужих областей не тронуто», печать канона совпадает). 10. Ядро не знает модулей ✓. 11. Отчёт ✓. 12. Готовые механизмы —
выше ✓. 13. `update_registries` — в коммите ✓.
