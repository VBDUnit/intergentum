# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Раннер тестов системы: `python -m tests [--slow] [-v]` (`reglament_dev_00_general` §13.7).

Порядок прогона — три ступени, каждая следующая начинается только если предыдущая зелёная:

1. **Реестры.** `tools/update_registries.py` обновляет генерируемые реестры по фактическому состоянию
   репозитория. Сломанный реестр останавливает прогон ДО discovery: тесты на устаревших реестрах
   проверяют не ту систему.
2. **Нулевой слой.** `tools/add_license_headers.py --check` (каждый файл кода несёт SPDX-заголовок) и
   `tools/check_module_docs.py` (формальности арх-доков модулей). Ненулевой код любого из них — провал
   прогона; «прощающего» режима нет.
3. **Слои тестов** (§13.4). По умолчанию — быстрые: contract, unit, integration, stand, lint, golden.
   Медленные (e2e, soak, chaos) — только по флагу `--slow` или `FMAOS_TESTS_SLOW=1`.

Инструментарий — только stdlib: `unittest` + `asyncio`; сторонних раннеров, плагинов и `conftest.py`
в системе не существует (доктрина stdlib распространяется на dev-контур). Пропусков «как flaky» нет:
нестабильный тест — найденная гонка, то есть баг (§13.6).

Скрипты нулевого слоя вызываются как функции (`importlib` + `main()`), а не подпроцессом: запуск
подпроцесса — внешний мир, и в коде системы он живёт только в телах актов.
"""
import importlib.util
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TESTS_DIR = os.path.join(ROOT, 'tests')

#: Быстрые слои — гоняются всегда (§13.4).
FAST_LAYERS = ('contract', 'unit', 'integration', 'stand', 'lint', 'golden')
#: Медленные слои — только по флагу: сутки soak и chaos в обычном прогоне не нужны (§13.4).
SLOW_LAYERS = ('e2e', 'soak', 'chaos')
#: Переменная окружения — вход для CI, где флаг командной строки задать некуда.
SLOW_ENV = 'FMAOS_TESTS_SLOW'
#: Минимальная версия Python — 3.11, и это жёсткий пол по физике, а не по вкусу: настройки, паспорта либ
#: и конфигурация заголовков лицензии читаются `tomllib`, а он появился ровно в 3.11; сторонний `tomli`
#: запрещён доктриной нуля зависимостей, то есть на 3.10 система не может прочитать свои настройки.
#: Рекомендуемая — 3.13+: там есть `sys._is_gil_enabled()` (дефолт `spin` Slim-примитивов и строка в
#: boot-лог); на версиях ниже атрибута нет, и код читает его через `getattr` с дефолтом «GIL включён».
#: Свободно-поточная сборка — не требование версии, а вторая сборка в CI (`sync-primitives` §10).
MIN_PYTHON = (3, 11)

USAGE = 'использование: python -m tests [--slow] [-v|--verbose] [-h|--help]'


def _load_tool(name):
    """Загрузить скрипт `tools/<name>.py` как модуль и вернуть его (нужен только его `main`)."""
    path = os.path.join(ROOT, 'tools', name + '.py')
    spec = importlib.util.spec_from_file_location('fmaos_tool_' + name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run_tool(name, argv):
    """Позвать `main()` скрипта `tools/<name>.py` с заданной командной строкой; вернуть его код возврата.

    `main()` этих скриптов читает `sys.argv` сам, поэтому строка подменяется на время вызова и
    возвращается обратно — чтобы флаги раннера не утекли в инструмент и наоборот.
    """
    module = _load_tool(name)
    saved = sys.argv
    sys.argv = [os.path.join(ROOT, 'tools', name + '.py')] + list(argv)
    try:
        return int(module.main() or 0)
    finally:
        sys.argv = saved


def _zero_layer():
    """Версия Python, реестры и нулевой слой. Возвращает 0, если всё чисто, иначе ненулевой код."""
    if sys.version_info < MIN_PYTHON:
        have = '.'.join(str(n) for n in sys.version_info[:3])
        need = '.'.join(str(n) for n in MIN_PYTHON)
        print(f'[ОТКАЗ] Python {have}: система требует {need} и выше — раньше нет `tomllib`, которым '
              f'читаются все настройки, а сторонний `tomli` запрещён доктриной (зависимостей ноль)')
        return 1
    print('=== реестры ===', flush=True)
    code = _run_tool('update_registries', [])
    if code:
        print('[ОТКАЗ] оркестратор реестров вернул', code, '— прогон остановлен до discovery', flush=True)
        return code
    print('=== нулевой слой: заголовки лицензии ===', flush=True)
    code = _run_tool('add_license_headers', ['--check'])
    if code:
        print('[ОТКАЗ] есть файлы без SPDX-заголовка; дописать: python tools/add_license_headers.py', flush=True)
        return code
    print('=== нулевой слой: формальности арх-доков модулей ===', flush=True)
    code = _run_tool('check_module_docs', [])
    if code:
        print('[ОТКАЗ] чекер арх-доков модулей нашёл нарушения формата', flush=True)
        return code
    print('=== охрана: канон против печати ===', flush=True)
    code = _run_tool('canon_guard', ['check'])
    if code:
        print('[ОТКАЗ] канон разошёлся с печатью; правка канона — вердиктом, затем '
              'python tools/canon_guard.py seal --verdict "<id>"')
        return code
    print('=== сторож: область захода против дифа ===', flush=True)
    code = _run_tool('canon_guard', ['guard'])
    if code:
        print('[ОТКАЗ] заход вышел за свою область (маркер — docs_ru/dev/TZ/CURRENT.toml)', flush=True)
        return code
    return 0


def _discover(layers):
    """Собрать один набор тестов из перечисленных слоёв; несуществующий слой — диагностируемая ошибка."""
    loader = unittest.defaultTestLoader
    suite = unittest.TestSuite()
    for layer in layers:
        start = os.path.join(TESTS_DIR, layer)
        if not os.path.isdir(start):
            raise FileNotFoundError(f'слой тестов не существует: tests/{layer} (см. reglament §13.4)')
        suite.addTests(loader.discover(start_dir=start, top_level_dir=ROOT))
    if loader.errors:
        for error in loader.errors:
            print(error, flush=True)
        raise ImportError('discovery не смог импортировать тесты — см. ошибки выше')
    return suite


def main(argv=None):
    """Точка входа раннера; код возврата ненулевой при любом провале любой ступени."""
    argv = list(sys.argv[1:] if argv is None else argv)
    if '-h' in argv or '--help' in argv:
        print(USAGE, flush=True)
        return 0
    slow = '--slow' in argv
    verbose = '-v' in argv or '--verbose' in argv
    unknown = [a for a in argv if a not in ('--slow', '-v', '--verbose')]
    if unknown:
        print('неизвестные аргументы:', ' '.join(unknown), flush=True)
        print(USAGE, flush=True)
        return 2
    # Вердикт архитектора (сессия фазы 0, заход 01): `tools/` и `tests/` — оснастка РАЗРАБОТКИ, а не
    # система; читать переменные окружения им можно. Внутри самой системы (`kernel/`, `modules/`, `sync/`)
    # внешняя среда — только актами внешнего взаимодействия, без исключений. Правило линтера 5.2 при
    # написании линтеров получит эту область исключением наравне с `print`.
    if os.environ.get(SLOW_ENV) == '1':
        slow = True

    code = _zero_layer()
    if code:
        return code

    layers = FAST_LAYERS + (SLOW_LAYERS if slow else ())
    print('=== слои:', ' '.join(layers), '===', flush=True)
    suite = _discover(layers)
    runner = unittest.TextTestRunner(verbosity=2 if verbose else 1)
    result = runner.run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == '__main__':
    sys.exit(main())
