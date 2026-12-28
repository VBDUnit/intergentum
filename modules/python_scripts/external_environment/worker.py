# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""Процесс скрипта Python (арх II.3.1, II.6, II.8) — исполняется В ОТДЕЛЬНОМ ПРОЦЕССЕ на настоящем CPython, где ядра
системы нет. Здесь действуют правила внешней среды: это чужой процесс, а не процесс системы.

Запуск: `<интерпретатор> [-u] worker.py <корень пакетов системы>`. Из корня берётся только протокол рамок ядра
(`kernel.transport.native_protocol` — ему ядро не нужно, им пользуется и универсальный воркер), после чего корень
уходит из пути импорта: скрипту наши пакеты не нужны.

**Три провода, одна речь** (решение архитектора 21.10 вместо именованного канала арх II.3.2). У процесса только
stdin, stdout и stderr, а говорить надо о трёх вещах: задание, вывод скрипта и запросы `sfs`. Поэтому настоящие
дескрипторы 0 и 1 воркер при старте забирает себе под рамки 078 (единица — один блок, `NativeTransportProtocol`),
а скрипту подставляет: на месте stdin — пустое устройство (чтение stdin не украдёт рамки), на месте stdout и stderr —
свои трубы, чей вывод воркер перекачивает рамками `('out', поток, байты)`. Подмена на уровне дескрипторов, а не
`sys.stdout`: программы, которые скрипт запустит сам, пишут прямо в дескриптор 1 — их вывод тоже попадёт в рамки и
не порвёт протокол. Настоящий stderr воркер оставляет себе для диагностики своей собственной поломки — его читает
хозяин и кладёт хвост в оповещение `worker_crashed`.

Рамки (значения — кортежи базового набора 078):

    хозяин → воркер    ('run', задание)        исполнить скрипт
                       ('catalog', задание)    загрузить фасады и описать их
                       ('reply', ответ)        ответ на запрос `sfs`
    воркер → хозяин    ('hello', сведения)     версия интерпретатора и состав библиотек (отпечаток окружения)
                       ('out', поток, байты)   вывод скрипта: 'stdout' или 'stderr'
                       ('ask', запрос)         запрос `sfs` к ядру ФС хозяина
                       ('trace', текст, деталь) пометка фасада (подмена, деградация)
                       ('limit', текст)        скрипт упёрся в потолок `sfs`
                       ('done', итог)          конец: значение или ошибка
                       ('catalog', записи)     описания фасадов

**Защиты здесь нет и не изображается** (арх II.2): потолки `sfs` — защита хозяина от объёма, правила путей — рамка
для скрипта, который ими пользуется; обычный `open()` идёт мимо всего этого, и это честно сказано агенту."""
import ast
import builtins
import importlib.util
import linecache
import os
import sys
import threading
import traceback
import types

HERE = os.path.dirname(os.path.realpath(__file__))
MODULE_DIR = os.path.dirname(HERE)
#: Файловый интерфейс семейства и разметка фасадов — копии либ модуля; фасады импортируют их по коротким именам.
MILIEU_DIR = os.path.join(MODULE_DIR, 'lib', 'milieu_fs')
FACADE_KIT_DIR = os.path.join(MODULE_DIR, 'lib', 'facade_kit')
#: Порция чтения трубы: размер трубы ОС по умолчанию (Linux — 64 КиБ).
READ_CHUNK = 65536
#: Имя скрипта в трассировках: сразу видно, что строка — из текста агента, а не из файла.
SCRIPT_NAME = '<script>'
#: Сколько ждать досылки вывода после конца скрипта, секунды: трубы закрываются сразу, если их не держит программа,
#: запущенная скриптом в фон; дольше ждать — задерживать ответ из-за чужого фонового процесса.
RELAY_DRAIN = 2.0
#: Объявление фасада в его файле — конвенция фасадов семейства (`facade_kit`): `ФАСАД` или `FACADE`.
FACADE_ATTRS = ('ФАСАД', 'FACADE')
#: Код выхода при поломке самого воркера (не скрипта): хозяин отличает его от обычного конца.
EXIT_BROKEN = 3


class Link:
    """Рамки 078 по настоящим stdin/stdout. Запись — под замком (перекачка вывода идёт из своих потоков), чтение —
    только из главного потока воркера (задание и ответы `sfs`)."""

    def __init__(self, in_fd, out_fd, protocol):
        self._in = in_fd
        self._out = out_fd
        self._protocol = protocol
        self._decoder = protocol.decoder()
        self._pending = []
        self._lock = threading.Lock()

    def send(self, value):
        data, _holds = self._protocol.encode_object(value)
        view = memoryview(data)
        with self._lock:
            while view:
                written = os.write(self._out, view)
                view = view[written:]

    def receive(self):
        while not self._pending:
            data = os.read(self._in, READ_CHUNK)
            if not data:
                raise EOFError('the host closed the channel')
            for unit in self._decoder.feed(data):
                if unit.kind != 'object':
                    raise ValueError(f'a host frame could not be restored: {unit.value!r}')
                self._pending.append(unit.value)
        return self._pending.pop(0)

    def ask(self, request):
        """Запрос `sfs` → ответ хозяина. Запросы последовательны: скрипт ждёт ответа."""
        self.send(('ask', request))
        kind, answer = self.receive()
        if kind != 'reply':
            raise ValueError(f'frame {kind!r} arrived instead of a reply')
        return answer


def _relay(link, fd, stream):
    """Перекачка трубы скрипта в рамки до конца трубы."""
    while True:
        data = os.read(fd, READ_CHUNK)
        if not data:
            break
        link.send(('out', stream, data))
    os.close(fd)


class Counter:
    """Организм фасадов (контракт `facade_kit.Organism`): счётчик, а не защита (арх II.4.2, II.4.3) — вегетативки у
    Python нет, учёт только для сведений."""

    __slots__ = ('work', 'memory', 'peak')

    def __init__(self):
        self.work = 0
        self.memory = 0
        self.peak = 0

    def stress(self, amount):
        self.work += max(int(amount), 1)

    def stress_magnitude(self, value, bits):
        self.work += max(abs(int(value)).bit_length() - int(bits), 0) + 1

    def charge(self, amount):
        self.memory += max(int(amount), 0)
        self.peak = max(self.peak, self.memory)

    def release(self, amount):
        self.memory = max(self.memory - max(int(amount), 0), 0)


class FacadeMilieu:
    """Окружение, которое конструктор типа фасада получает единственным аргументом (арх II.4.3): организм, трасса,
    файловая система."""

    __slots__ = ('organism', 'sfs', '_link')

    def __init__(self, organism, sfs, link):
        self.organism = organism
        self.sfs = sfs
        self._link = link

    def trace(self, text, detail=None):
        self._link.send(('trace', str(text), None if detail is None else str(detail)))


class ClosedFileSystem:
    """`sfs` без объявленных путей: любой вызов — внятный отказ «доступ закрыт», а не `AttributeError` у `None`."""

    __slots__ = ()

    def __getattr__(self, name):
        def refused(*_args, **_kwargs):
            raise PermissionError(13, 'Permission denied')
        return refused


def _load_file(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f'cannot be read as a Python module: {path}')
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _declaration(module, path):
    for attribute in FACADE_ATTRS:
        found = getattr(module, attribute, None)
        if found is not None:
            return found
    raise ImportError(f'the file declares no facade ({" / ".join(FACADE_ATTRS)}): {path}')


def _facade(index, path):
    """Загрузить файл фасада под служебным именем → объявление (`facade_kit.Facade`)."""
    stem = os.path.splitext(os.path.basename(path))[0]
    return _declaration(_load_file(f'python_scripts_facade_{index}_{stem}', path), path)


def _sfs(link, job, organism):
    """Файловая система скрипта: правила пути поверх ядра на рамках; без правил — закрыта."""
    rules = job.get('rules')
    if not rules:
        return ClosedFileSystem()
    core_module = _load_file('python_scripts_stdio_core', os.path.join(HERE, 'stdio_core.py'))
    import fs_layer
    import milieu_fs

    class LimitedMilieu(milieu_fs.Milieu):
        """Потолок `sfs` — ещё и рамка хозяину: оператору сказать, какой именно потолок сработал (§14а)."""

        __slots__ = ()

        def учесть_запись(self, байт):
            try:
                super().учесть_запись(байт)
            except milieu_fs.ПределПревышен as error:
                link.send(('limit', str(error)))
                raise

    limits = job['limits']
    core = core_module.StdioCore(link.ask, job['base'], job['window'], job['inline'])
    milieu = LimitedMilieu(organism=organism, core=fs_layer.RuledCore(
                               core, [tuple(rule) for rule in rules], link_mode=job.get('link_mode', 'deny'),
                               link_exceptions=job.get('link_exceptions') or None),
                           предел_байт=limits['bytes'], предел_записей=limits['writes'],
                           предел_операции=limits['operation'])
    return milieu.sfs


def _cap_memory(megabytes):
    """Стена ОС на адресное пространство процесса (POSIX); на Windows стены этим способом нет — без неё."""
    if megabytes <= 0:
        return
    try:
        import resource
    except ImportError:
        return
    cap = megabytes * 1024 * 1024
    _soft, hard = resource.getrlimit(resource.RLIMIT_AS)
    resource.setrlimit(resource.RLIMIT_AS, (cap, cap if hard == resource.RLIM_INFINITY or hard > cap else hard))


def _fingerprint():
    """Состав установленных библиотек парами «имя, версия» (арх II.5.3) — стандартными средствами языка."""
    from importlib import metadata
    pairs = set()
    for distribution in metadata.distributions():
        name = distribution.metadata['Name']
        if name:
            pairs.add((name.lower(), distribution.version or ''))
    return {'python': sys.version.split()[0], 'packages': sorted(pairs)}


def _item(value):
    if isinstance(value, (bytes, bytearray, memoryview)):
        return ('bytes', bytes(value))
    if isinstance(value, str):
        return ('text', value)
    return ('text', repr(value))


def _portable(value):
    """Значение скрипта в виде, который едет рамкой (арх §6): байты — байтами, список и кортеж — поэлементно,
    прочее — текстом."""
    if value is None:
        return None
    if isinstance(value, (list, tuple)):
        return ('items', [_item(element) for element in value])
    return ('item', _item(value))


def _script_traceback(error):
    """Трассировка ошибки — только кадры самого скрипта и строка исключения. Кадры воркера и кадры внутри пакетов
    (пути к файлам фасада и его либы) агенту не показываются: он видит свою программу и ошибку, как от любой
    библиотеки, а устройство пакетов — служебное (контур виртуальной реальности, вердикт 22.10)."""
    frames = [frame for frame in traceback.extract_tb(error.__traceback__) if frame.filename == SCRIPT_NAME]
    lines = traceback.format_exception_only(type(error), error)
    if not frames:
        return ''.join(lines)
    return 'Traceback (most recent call last):\n' + ''.join(traceback.format_list(frames)) + ''.join(lines)


def _execute(script, namespace):
    """Исполнить скрипт; значение последнего выражения — итог (как в интерактивном Python)."""
    tree = ast.parse(script, SCRIPT_NAME, 'exec')
    tail = None
    if tree.body and isinstance(tree.body[-1], ast.Expr):
        tail = ast.Expression(tree.body.pop().value)
    linecache.cache[SCRIPT_NAME] = (len(script), None, script.splitlines(True), SCRIPT_NAME)
    exec(compile(tree, SCRIPT_NAME, 'exec'), namespace)
    return eval(compile(tail, SCRIPT_NAME, 'eval'), namespace) if tail is not None else None


def _run(link, job):
    organism = Counter()
    _cap_memory(job.get('memory_cap_mb', 0))
    sfs = _sfs(link, job, organism)
    milieu = FacadeMilieu(organism, sfs, link)
    output = _load_file('python_scripts_publish', os.path.join(HERE, 'publish.py'))
    namespace = {'__name__': '__main__', '__builtins__': builtins, 'sfs': sfs,
                 'publish_result': output.publisher(link.ask, sfs)}
    # Входы аргумента `inputs` — переменными скрипта (письмо сессии графов 02.11); совпадение с `sfs` и точками входа
    # пакетов хозяин отверг до запуска.
    namespace.update(job.get('inputs') or {})
    for index, path in enumerate(job.get('facades') or ()):
        try:
            facade = _facade(index, path)
        except Exception as error:          # граница чужого файла: сломанный фасад — итог, а не поломка воркера
            return {'outcome': 'facade', 'path': path,
                    'error': ''.join(traceback.format_exception_only(type(error), error)).strip()}
        package = types.ModuleType(facade.name)
        for name, factory in facade.entries.items():
            if name in ('publish_result', 'sfs', 'feed_attachments_dir'):
                return {'outcome': 'facade', 'path': path, 'error': f'reserved script name: {name}'}
            entry = factory(milieu)
            namespace[name] = entry
            setattr(package, name, entry)
        sys.modules[facade.name] = package
    try:
        value = _execute(job['script'], namespace)
    except SystemExit as error:
        code = error.code if isinstance(error.code, int) or error.code is None else 1
        return {'outcome': 'exit', 'exit_code': code or 0, 'work': organism.work}
    except SyntaxError as error:
        return {'outcome': 'error', 'kind': 'syntax',
                'error': ''.join(traceback.format_exception_only(type(error), error))}
    except MemoryError as error:
        return {'outcome': 'error', 'kind': 'memory', 'error': _script_traceback(error)}
    except Exception as error:              # исключение скрипта — его итог: трассировка агенту
        return {'outcome': 'error', 'kind': 'exception', 'error': _script_traceback(error)}
    return {'outcome': 'ok', 'value': _portable(value), 'work': organism.work}


def _catalog(job):
    """Описать фасады: имя, описание, точки входа, типы, разделы — чтобы хозяин знал имена, не исполняя чужой код."""
    records = {}
    for index, path in enumerate(job['paths']):
        try:
            facade = _facade(index, path)
        except Exception as error:          # граница чужого файла: сломанный фасад — запись с причиной
            records[path] = {'error': ''.join(traceback.format_exception_only(type(error), error)).strip()}
            continue
        records[path] = {'name': facade.name, 'description': facade.description,
                         'entries': sorted(facade.entries), 'types': [cls.__name__ for cls in facade.objects],
                         'groups': [(group.name, group.description) for group in facade.groups]}
    return records


def _detach_streams():
    """Забрать настоящие 0 и 1 под рамки, подставить скрипту пустой вход и свои трубы вывода. → (вход рамок, выход
    рамок, диагностика, пустое устройство, трубы вывода)."""
    frames_in = os.dup(0)
    frames_out = os.dup(1)
    diagnostics = os.dup(2)
    null = os.open(os.devnull, os.O_RDWR)
    os.dup2(null, 0)
    pipes = []
    for target, stream in ((1, 'stdout'), (2, 'stderr')):
        read_end, write_end = os.pipe()
        os.dup2(write_end, target)
        os.close(write_end)
        pipes.append((read_end, stream))
    return frames_in, frames_out, diagnostics, null, pipes


def _close_streams(null, relays):
    """Конец скрипта: сбросить буферы, отдать трубам конец (дескрипторы 1 и 2 — на пустое устройство) и дать
    перекачке досослать вывод."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except (OSError, ValueError):
            pass                            # поток закрыт скриптом — сбрасывать нечего
    os.dup2(null, 1)
    os.dup2(null, 2)
    for relay in relays:
        relay.join(RELAY_DRAIN)


def main():
    system_root = sys.argv[1]
    if sys.path and os.path.realpath(sys.path[0] or '.') == HERE:
        sys.path.pop(0)                     # каталог воркера скрипту не нужен
    frames_in, frames_out, diagnostics, null, pipes = _detach_streams()
    try:
        sys.path.insert(0, system_root)
        from kernel.serialization.structural import (RECIPIENT_PROCESS_WITH_KERNEL, DetachedUnpackContext,
                                                     PackModes)
        from kernel.transport.native_protocol import NativeTransportProtocol
        sys.path.remove(system_root)
        protocol = NativeTransportProtocol(pack_modes=PackModes(recipient=RECIPIENT_PROCESS_WITH_KERNEL),
                                           unpack_context=DetachedUnpackContext(sync_file_reads=True))
        link = Link(frames_in, frames_out, protocol)
        relays = [threading.Thread(target=_relay, args=(link, fd, stream), daemon=True) for fd, stream in pipes]
        for relay in relays:
            relay.start()
        kind, job = link.receive()
        sys.path[:0] = [MILIEU_DIR, FACADE_KIT_DIR]
        import facade_kit  # noqa: F401 — разметка фасадов в `sys.modules` под коротким именем до первого фасада
        if kind == 'catalog':
            result = ('catalog', _catalog(job))
        else:
            if job.get('fingerprint'):
                link.send(('hello', _fingerprint()))
            result = ('done', _run(link, job))
        _close_streams(null, relays)
        link.send(result)
    except BaseException:                   # граница процесса: поломка самого воркера — хозяину в диагностику
        os.write(diagnostics, traceback.format_exc().encode('utf-8', 'replace'))
        os._exit(EXIT_BROKEN)
    os._exit(0)                             # потоки, оставленные скриптом, не держат процесс


if __name__ == '__main__':
    main()
