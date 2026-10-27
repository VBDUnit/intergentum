# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Раннер тестов системы: `python -m tests [--slow|--nightly] [-v] [--shard K/N]` (`reglament_dev_00_general` §13.7).

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.** Раннер живёт в
> `tests/_support/` (прямой внешний мир в тестах — аргументы командной строки, окружение, часы сторожа, выход процесса —
> разрешён только здесь и в стендах); `tests/__main__.py` — тонкая точка входа `python -m tests`.

Порядок прогона — три ступени, каждая следующая начинается только если предыдущая зелёная:

1. **Реестры.** `tools/update_registries.py` обновляет генерируемые реестры по фактическому состоянию
   репозитория. Сломанный реестр останавливает прогон ДО discovery: тесты на устаревших реестрах
   проверяют не ту систему.
2. **Нулевой слой.** `tools/add_license_headers.py --check` (каждый файл кода несёт SPDX-заголовок) и
   `tools/check_module_docs.py` (формальности арх-доков модулей). Ненулевой код любого из них — провал
   прогона; «прощающего» режима нет.
3. **Слои тестов** (§13.4). По умолчанию — быстрые: contract, unit, integration, stand, lint, golden, chaos.
   Медленные (e2e, soak) — только по флагу `--slow` или `FMAOS_TESTS_SLOW=1`. Chaos — быстрый слой (ТЗ 1.15ж, пакет 5.4,
   вердикт 9.3): это короткие проверки поведения «система деградирует честно», а не нагрузка; под `--slow` они не
   исполнялись ни в CI, ни перед вливанием. Замеры со строгими порогами в миллисекундах — измерение шума общей машины, а
   не поведение, — живут в медленном слое (`tests/soak/`), в быстром от них остаётся функциональная короткая версия.
   **Ночной слой** (`tests/nightly/`, вердикт архитектора к отчёту 1.15ж, вопрос 14) — сверхтяжёлые прогоны на ночь:
   по флагу `--nightly` или `FMAOS_TESTS_NIGHTLY=1` идут все слои и он; потолок одного ночного теста —
   `NIGHTLY_TEST_TIMEOUT`, остальные живут под общим. В soak от ночного прогона остаётся облегчённая версия,
   укладывающаяся в общий потолок. Ночным потолком не злоупотреблять: тест туда — только если он по своей сути
   часовой, а не потому что не уложился.

**Сторож зависания.** Каждый тест идёт под сторожем: не уложился в потолок (`FMAOS_TEST_TIMEOUT`, по умолчанию
`DEFAULT_TEST_TIMEOUT` секунд) — в stderr печатаются имя теста, стеки всех потоков и стек каждой асинхронной
задачи цикла теста (у зависшего асинхронного теста главный поток стоит в `select`, и место зависания видно только
по задачам), и процесс завершается с ошибкой. Зависание видно через минуты и со стеком, а не через часы по таймауту
CI. Сторож — поток раннера (оснастка разработки, не система); на случай, если он сам не проснётся (GIL в C-коде),
страхует `faulthandler.dump_traceback_later` через `HANG_BACKSTOP` секунд после потолка. Имя идущего теста —
ещё и в `tests/_out/current_test.txt`. В конце прогона — самые медленные тесты.

**Шарды.** `--shard K/N` — прогнать K-ю из N долей быстрых слоёв: тесты по порядку имени раскладываются по кругу,
доли не пересекаются и вместе дают весь набор; соседние по имени тесты (части одного тяжёлого стенда) расходятся по
разным долям. CI гоняет каждую версию Python N параллельными заданиями. Нулевой слой (реестры, заголовки, канон,
сторож) идёт в каждой доле — он короткий, а доля без него проверяла бы не ту систему.

Инструментарий — только stdlib: `unittest` + `asyncio`; сторонних раннеров, плагинов и `conftest.py`
в системе не существует (доктрина stdlib распространяется на dev-контур). Пропусков «как flaky» нет:
нестабильный тест — найденная гонка, то есть баг (§13.6).

Скрипты нулевого слоя вызываются как функции (`importlib` + `main()`), а не подпроцессом: запуск
подпроцесса — внешний мир, и в коде системы он живёт только в телах актов.
"""
import asyncio
import faulthandler
import importlib.util
import os
import sys
import threading
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TESTS_DIR = os.path.join(ROOT, 'tests')

#: Быстрые слои — гоняются всегда (§13.4). Chaos здесь: его тесты — секунды, проверяют поведение (честная деградация),
#: и в медленном слое они не исполнялись нигде (ТЗ 1.15ж, пакет 5.4, вердикт 9.3).
#: Frontend — тесты фронтенда модуля gui на node (решение владельца 27.10): node — оснастка разработчика, не
#: зависимость системы; нет node — пропуск с причиной, а не провал.
FAST_LAYERS = ('contract', 'unit', 'integration', 'stand', 'lint', 'golden', 'chaos', 'frontend')
#: Медленные слои — только по флагу: сутки soak, замеры с порогами и e2e в обычном прогоне не нужны (§13.4).
SLOW_LAYERS = ('e2e', 'soak')
#: Ночной слой — только по флагу `--nightly` (вердикт к отчёту 1.15ж, вопрос 14): поверх всех остальных.
NIGHTLY_LAYERS = ('nightly',)
#: Переменная окружения — вход для CI, где флаг командной строки задать некуда.
SLOW_ENV = 'FMAOS_TESTS_SLOW'
NIGHTLY_ENV = 'FMAOS_TESTS_NIGHTLY'
#: Минимальная версия Python — 3.11, и это жёсткий пол по физике, а не по вкусу: настройки, паспорта либ
#: и конфигурация заголовков лицензии читаются `tomllib`, а он появился ровно в 3.11; сторонний `tomli`
#: запрещён доктриной нуля зависимостей, то есть на 3.10 система не может прочитать свои настройки.
#: Рекомендуемая — 3.13+: там есть `sys._is_gil_enabled()` (дефолт `spin` Slim-примитивов и строка в
#: boot-лог); на версиях ниже атрибута нет, и код читает его через `getattr` с дефолтом «GIL включён».
#: Свободно-поточная сборка — не требование версии, а вторая сборка в CI (`sync-primitives` §10).
MIN_PYTHON = (3, 11)

#: Потолок одного теста, секунды. Физика: самый долгий законный тест — стенд с настоящими процессами, его
#: внутренний дедлайн ожидания ребёнка (`CHILD_DEADLINE`) — 60 с; потолок вдвое выше, с запасом на медленную
#: свободно-поточную сборку CI. Тест дольше — зависание, а не «медленный тест».
DEFAULT_TEST_TIMEOUT = 120
TIMEOUT_ENV = 'FMAOS_TEST_TIMEOUT'
#: Потолок одного ночного теста, секунды: ночь — восемь-десять часов, и один тест не должен съедать её целиком —
#: зависший ночной тест обрывает весь прогон, а к утру должно успеть остальное. Четыре часа с хвостом.
NIGHTLY_TEST_TIMEOUT = 4 * 3600 + 9 * 60 + 5
#: Префикс идентификатора ночного теста: по нему сторож выбирает потолок.
NIGHTLY_PREFIX = 'tests.nightly.'
#: Страховка поверх сторожа, секунды после потолка: `faulthandler` печатает стеки и завершает процесс сам.
HANG_BACKSTOP = 30
#: Код выхода процесса тестов при зависании (не 1 — чтобы отличать от обычного красного прогона).
HANG_EXIT_CODE = 3
#: Файл с именем идущего теста; `FMAOS_CURRENT_TEST` — свой путь (параллельные прогоны на одной машине и тест
#: сторожа не делят один файл).
CURRENT_TEST_ENV = 'FMAOS_CURRENT_TEST'
CURRENT_TEST = os.environ.get(CURRENT_TEST_ENV) or os.path.join(TESTS_DIR, '_out', 'current_test.txt')
#: Сколько самых медленных тестов показать в конце прогона.
SLOWEST_SHOWN = 10

USAGE = 'использование: python -m tests [--slow|--nightly] [-v|--verbose] [--shard K/N] [-h|--help]'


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


def _flatten(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from _flatten(item)
        else:
            yield item


def _parse_shard(text):
    """`K/N` → `(K, N)`, 1 ≤ K ≤ N; иное — `ValueError` с причиной."""
    parts = text.split('/')
    if len(parts) != 2 or not all(part.isdigit() for part in parts):
        raise ValueError(f'--shard {text!r}: ожидается K/N, например 2/3')
    index, count = int(parts[0]), int(parts[1])
    if count < 1 or not 1 <= index <= count:
        raise ValueError(f'--shard {text!r}: нужно 1 ≤ K ≤ N')
    return index, count


def _shard(suite, index, count):
    """K-я из N долей набора: тесты по порядку имени — по кругу."""
    tests = sorted(_flatten(suite), key=lambda test: test.id())
    return unittest.TestSuite(tests[index - 1::count])


class _HangWatchdog:
    """Поток-сторож: один на прогон; тест сообщает о начале и конце, просрочка — диагностика и выход."""

    def __init__(self, stream=None):
        self._stream = stream or sys.stderr
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._current = None                          # (тест, срок по monotonic, потолок)
        self._thread = threading.Thread(target=self._watch, name='tests.hang_watchdog', daemon=True)
        self._thread.start()

    def arm(self, test, timeout):
        with self._lock:
            self._current = (test, time.monotonic() + timeout, timeout)
        faulthandler.dump_traceback_later(timeout + HANG_BACKSTOP, exit=True)
        self._wake.set()

    def disarm(self):
        with self._lock:
            self._current = None
        faulthandler.cancel_dump_traceback_later()

    def _watch(self):
        while True:
            with self._lock:
                current = self._current
            if current is None:
                self._wake.wait()
                self._wake.clear()
                continue
            test, deadline, timeout = current
            left = deadline - time.monotonic()
            if left > 0:
                self._wake.wait(left)
                self._wake.clear()
                continue
            with self._lock:
                if self._current is not current:      # тест успел закончиться
                    continue
            self._report(test, timeout)
            os._exit(HANG_EXIT_CODE)

    def _report(self, test, timeout):
        out = self._stream
        out.write(f'\n[ЗАВИСАНИЕ] тест {test.id()} не уложился в {timeout:g} с — стеки потоков и задач, выход\n')
        out.flush()
        faulthandler.dump_traceback(file=out, all_threads=True)
        loop = _test_loop(test)
        if loop is not None:
            out.write('--- асинхронные задачи цикла теста ---\n')
            for task in list(asyncio.all_tasks(loop)):
                out.write(f'{task!r}\n')
                task.print_stack(file=out)
        out.flush()


def _test_loop(test):
    """Цикл событий асинхронного теста (`IsolatedAsyncioTestCase` держит его в своём раннере), иначе `None`."""
    runner = getattr(test, '_asyncioRunner', None)
    if runner is None:
        return None
    try:
        return runner.get_loop()
    except RuntimeError:                              # раннер ещё не поднят или уже закрыт
        return None


class _WatchedResult(unittest.TextTestResult):
    """Результат прогона со сторожем зависания и замером времени каждого теста."""
    timeout = DEFAULT_TEST_TIMEOUT
    watchdog = None

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.durations = []
        self._started = None
        if _WatchedResult.watchdog is None:
            _WatchedResult.watchdog = _HangWatchdog()

    def startTest(self, test):
        with open(CURRENT_TEST, 'w', encoding='utf-8') as stream:
            stream.write(f'{test.id()}\n')
        self.watchdog.arm(test, timeout_for(test.id(), self.timeout))
        self._started = time.monotonic()
        super().startTest(test)

    def stopTest(self, test):
        self.watchdog.disarm()
        self.durations.append((time.monotonic() - self._started, test.id()))
        super().stopTest(test)


def _timeout():
    raw = os.environ.get(TIMEOUT_ENV)
    if raw is None:
        return DEFAULT_TEST_TIMEOUT
    value = float(raw)
    if value <= 0:
        raise ValueError(f'{TIMEOUT_ENV}={raw!r}: потолок теста — положительное число секунд')
    return value


def timeout_for(test_id, common):
    """Потолок теста: ночному — ночной, остальным — общий (`common`, из окружения или по умолчанию)."""
    return NIGHTLY_TEST_TIMEOUT if test_id.startswith(NIGHTLY_PREFIX) else common


def layers_for(slow, nightly):
    """Слои прогона: быстрые всегда; медленные — по `--slow`; ночь — все и ночной."""
    if nightly:
        return FAST_LAYERS + SLOW_LAYERS + NIGHTLY_LAYERS
    return FAST_LAYERS + (SLOW_LAYERS if slow else ())


def _print_slowest(result):
    print(f'=== самые медленные тесты (потолок одного — {result.timeout:g} с) ===', flush=True)
    for seconds, test_id in sorted(result.durations, reverse=True)[:SLOWEST_SHOWN]:
        print(f'{seconds:8.2f} с  {test_id}', flush=True)


def main(argv=None):
    """Точка входа раннера; код возврата ненулевой при любом провале любой ступени."""
    argv = list(sys.argv[1:] if argv is None else argv)
    if '-h' in argv or '--help' in argv:
        print(USAGE, flush=True)
        return 0
    shard = None
    if '--shard' in argv:
        at = argv.index('--shard')
        if at + 1 >= len(argv):
            print('--shard без значения', flush=True)
            print(USAGE, flush=True)
            return 2
        shard = _parse_shard(argv[at + 1])
        del argv[at:at + 2]
    slow = '--slow' in argv
    nightly = '--nightly' in argv
    verbose = '-v' in argv or '--verbose' in argv
    unknown = [a for a in argv if a not in ('--slow', '--nightly', '-v', '--verbose')]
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
    if os.environ.get(NIGHTLY_ENV) == '1':
        nightly = True

    code = _zero_layer()
    if code:
        return code

    layers = layers_for(slow, nightly)
    print('=== слои:', ' '.join(layers), '===', flush=True)
    suite = _discover(layers)
    if shard is not None:
        suite = _shard(suite, *shard)
        print(f'=== доля {shard[0]}/{shard[1]}: тестов {suite.countTestCases()} ===', flush=True)
    os.makedirs(os.path.dirname(CURRENT_TEST), exist_ok=True)
    _WatchedResult.timeout = _timeout()
    runner = unittest.TextTestRunner(verbosity=2 if verbose else 1, resultclass=_WatchedResult)
    result = runner.run(suite)
    _print_slowest(result)
    return 0 if result.wasSuccessful() else 1


