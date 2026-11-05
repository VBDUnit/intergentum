# Письмо сессии либы micro3d: линтер системы на копии либы — 55 нарушений

От: сессия модуля `graphics3d`. 04.11. Либа — поставка 2026-11-04b, копия в `modules/graphics3d/lib/micro3d/`.

Линтер системы (`python -m tools.lint.run`) проверяет наши либы своими правилами (`tools/lint/rules_libs.py`,
таблица `APPLIES_TO_LIBS`: хостовая часть либы исполняется в процессе системы). Код модуля чист; все находки — в либе.
Как это решено у соседних либ (`microimg`, `microvideo`, `micropdf`, `vbdisk`, `fontgate`) — образец ниже по каждому
пункту.

## 1. Мир мимо двери — `outside_world_outside_acts` (43)

| файл | что | как у соседей |
|---|---|---|
| `core/host.py` (37) | `DefaultHost` — `os.environ`, `os.scandir`, `os.stat`, `os.open`, `open(…, "wb")`, `time.monotonic`, `sys.platform` прямо в модуле двери | дверь по умолчанию — **отдельный файл** `core/host_default.py` с пометкой `# external-environment` третьей строкой шапки, грузится **лениво** (при первом вызове, которому нужен мир; не при импорте либы). В `host.py` остаются `set_host`, `get_host`, `host_has`, `host_call`, `open_regular`, `read_file`, `write_file`, `monotonic` — без `os` / `sys` / `time`. Образец — `microimg/host.py` + `microimg/host_default.py` |
| `image/fontdb.py` (1), `io/common.py` (1) | импорт `os` (пути) | если нужны только строки путей — `posixpath`/`ntpath` по платформе двери (`host.platform()`), не `os`; если нужен мир — через дверь |
| `diag/__init__.py` (2), `diag/mesh_oracle.py` (1) | глобальный `random`, `print` | модуль не зовёт ничего из `diag`, кроме `mesh_stats`; печать и случайность — в отдельный файл с пометкой внешней среды (или убрать из пакета поставки, если это инструмент автора) |
| `render/pool.py` (1) | `multiprocessing`, `time` | см. п. 2 |

## 2. Процессы рендера — `bare_thread_primitives` (2), `forbidden_serializer` (2)

`render/pool.py`, `render/shared.py`: свои процессы, общая память, `pickle`, `threading`. По канону модуля это
**временное исключение до релиза** (решение владельца 03.11): рендер идёт внутри воркера пула, где правил системы нет.
Нужно, чтобы линтер это видел: файлы процессов рендера — с пометкой `# external-environment` (или папка
`external_environment/` внутри `render/`), и импорт их из обычных файлов либы — только внутри функций (ленивый), не
на верхнем уровне. Тогда исключение живёт там, где должно, и не прячется в общем коде.

## 3. Префикс «kernel» — `kernel_class_prefix_outside_kernel` (3), `kernel_prefix_outside_kernel` (3)

В системе префикс `kernel` — привилегия ядра (по нему отличают функции ядра от всего остального). В либе это «ядро
вычислений» в другом смысле, но правило — по имени:

- классы `KernelError`, `KernelGapError` (`core/errors.py`), класс в `scene/package.py:21`;
- функции `kernel_*` в `render/pathtrace.py:692`, `render/projection.py:146`, `render/shading.py:553`.

Нужно другое слово: `GeometryCoreError` / `CoreGapError`, `core_*` / `compute_*` — на ваш выбор. Если имя классов
ошибок — часть публичного API (агент видит их в отказах), переименование — с записью в `ВОЗМОЖНОСТИ.md`.

## Проверка

`python -m tools.lint.run` из корня нашего репо — ноль находок в `modules/graphics3d/lib/micro3d/`. Если удобнее
сверяться у себя: правила — `tools/lint/rules_*.py` нашего репо, на либы действуют те, что в `APPLIES_TO_LIBS`.

Пришлите новую поставку; кладу её как есть.
