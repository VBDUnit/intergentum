# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Комбинаторный стенд цепочек (ТЗ 1.11г §1 п.21–24): цепочки собираются из каталога эффекторов по всем осям —
вид (кодировщик, декодировщик, конвертер, обработчик, анализатор, генератор), мощность звена (элемент/поток на входе
и выходе), комплекты тел (только синхронное, только асинхронное, оба), исполнение в процессе или в пуле, один чанк
или набор чанков на выходе, вид входного чанка (текст, горячий, холодный), длина от одного звена до длинных — и
каждая исполняется во всех режимах (попытка синхронно, где есть смысл; асинхронно с объединением пуловых звеньев и
без). Оракул попытки: холодный вход синхронному телу не даётся — «не удалось» целиком; асинхронный запуск такого
звена без асинхронного тела — ошибка с подсказкой, кроме процесса-воркера, где файл читается синхронно. Ошибка звена
называет звено; исключение внутри объединённого сегмента — тоже (сегмент запоминает упавшее звено), смерть воркера
или таймаут посреди сегмента — тоже (по последней метке хода, которую сегмент ставит перед каждым шагом звена;
метка не успела доехать — звено не названо, и это расхождение). Результат сверяется с
эталонной моделью (`matrix_model`). Расхождения не обрывают прогон: собираются все и печатаются группами — по ним
ищется причина, а не первый симптом.

Короткие цепочки (1–2 звена) перебираются полностью по классам поведения; длинные — псевдослучайно с фиксированным
зерном (детерминированно). Пул — внутрипроцессный (та же укладка через границу, без процессов — для скорости
перебора) с потолком в один воркер; настоящие процессы — короткими прогонами здесь же, а все прогоны целиком в
настоящих процессах и с телами ссылкой на файл — медленный слой (`tests/soak/kernel/multimodal_manager/`)."""
import asyncio
import itertools
import re

from kernel.entities.chunks import TextChunk
from kernel.multimodal import (EXECUTION_BOTH, EXECUTION_IN_PROCESS_ONLY, EXECUTION_POOL_ONLY, Analyzer, Converter, Decoder,
                               EffectorChainError, EffectorExecutionError, Encoder, Field, Generator, Processor,
                               SyncAttemptRefusedError)
from tests._support import world
from tests._support.waiting import wait_until_async
from tests.contract.kernel.multimodal_manager import matrix_model as model
from tests.contract.kernel.multimodal_manager import matrix_sessions as sessions
from tests.contract.kernel.multimodal_manager._support import MultimodalAsyncCase, as_module, within

TEXT = ('text/plain',)
#: Типы входа и выхода чанковых звеньев: текст и бинарный вид стенда.
TYPES = ('text/plain', sessions.BINARY)
#: Вход цепочки — длиннее шапки блока (64 байта в ядре тестов), иначе холодному телу нечего уносить в файл.
LONG = 'вход-' + '0123456789' * 12
#: Виды входного чанка: текст, бинарный горячий (тело в памяти), бинарный холодный (тело в своп-файле).
CHUNK_FORMS = ('text', 'hot', 'cold')
#: Виды отказа падающих звеньев: исключение, смерть процесса воркера, зависание дольше таймаута задачи.
FAILURES = {'x': ('SyncFail', 'AsyncFail'), 'd': ('SyncDie', 'AsyncDie'), 't': ('SyncHang', 'AsyncHang')}
#: Комплекты тел: только синхронное, только асинхронное, оба.
BODIES = ('s', 'a', 'b')
CHUNK_KINDS = ('processor', 'converter', 'encoder', 'decoder')
POOL_ONLY_KINDS = ('encoder', 'decoder')


class Variant:
    """Вариант звена каталога: паспорт и его модель."""

    def __init__(self, kind, card, bodies, place, multi, failing=None):
        """`bodies`: `'s'` — только синхронное тело, `'a'` — только асинхронное, `'b'` — оба; `place`: `'p'` — только в
        процессе, `'w'` — только в пуле, `'b'` — где скажет вызывающий; `failing`: вид отказа из `FAILURES` или `None`."""
        self.kind, self.card, self.bodies, self.place, self.multi = kind, card, bodies, place, multi
        self.failing = failing
        role = model.ANALYZER if kind == 'analyzer' else model.GENERATOR if kind == 'generator' else model.CHUNKS
        code = f'{card}{failing or ""}_{bodies}_{place}_{"m" if multi else "1"}'
        self.name = f'{kind}_text_{code}'
        self.link = model.Link(role, card, f'{kind[:2].upper()}{code.replace("_", "")}', 2, multi)

    def in_pool(self, preferred=None):
        return self.place == 'w' or (self.place == 'b' and preferred == 'pool')

    def sync_possible(self, preferred=None):
        """Есть смысл пытаться синхронно: синхронное тело есть и место — процесс."""
        return self.bodies != 'a' and not self.in_pool(preferred)

    def sync_body_only(self):
        return self.bodies == 's'

    def passport(self):
        link = self.link
        if self.failing:
            sync_class, async_class = (getattr(sessions, name) for name in FAILURES[self.failing])
        else:
            sync_class, async_class = sessions.SyncLink, sessions.AsyncLink
        session = async_class if self.bodies == 'a' else sync_class
        common = dict(name=self.name, session=session, async_session=async_class if self.bodies == 'b' else None,
                      parameters=(Field('role', 'str', default=link.role), Field('card', 'str', default=link.card),
                                  Field('tag', 'str', default=link.tag), Field('count', 'int', default=link.count),
                                  Field('multi', 'bool', default=link.multi)),
                      execution={'p': EXECUTION_IN_PROCESS_ONLY, 'w': EXECUTION_POOL_ONLY, 'b': EXECUTION_BOTH}[self.place],
                      input_stream=model.input_stream(link), output_stream=model.output_stream(link), max_duration=9.05)
        if self.kind == 'processor':
            return Processor(types=TYPES, **common)
        if self.kind == 'converter':
            return Converter(pairs={t: t for t in TYPES}, **common)
        if self.kind == 'encoder':
            return Encoder(input_types=TYPES, output_types=TYPES, lossless_compression=False, lossy_compression=False,
                           **common)
        if self.kind == 'decoder':
            return Decoder(input_types=TYPES, output_types=TYPES, **common)
        if self.kind == 'analyzer':
            return Analyzer(input_types=TYPES, **common)
        return Generator(output_types=TEXT, **common)


def catalog():
    """Все варианты: виды × мощности × комплекты тел × место × набор чанков (у анализатора набора нет)."""
    variants = []
    for kind in CHUNK_KINDS + ('analyzer', 'generator'):
        places = ('w',) if kind in POOL_ONLY_KINDS else ('p', 'w', 'b') if kind == 'processor' else ('p', 'w')
        multis = (False,) if kind == 'analyzer' else (False, True)
        for card, bodies, place, multi in itertools.product(model.CARDS, BODIES, places, multis):
            variants.append(Variant(kind, card, bodies, place, multi))
    for card, bodies, place in itertools.product(model.CARDS, ('s', 'a'), ('p', 'w')):
        variants.append(Variant('processor', card, bodies, place, False, failing='x'))
    for mode, card, bodies in itertools.product(('d', 't'), model.CARDS, ('s', 'a')):
        variants.append(Variant('processor', card, bodies, 'w', False, failing=mode))   # только в пуле
    return variants


def behaviour_classes(variants):
    """Классы поведения для полного перебора: роль × мощность × комплект тел (одно: синхронное или асинхронное — оба
    покрыты длинными цепочками) × место × набор (вид чанкового звена — обработчик: кодеки отличаются лишь
    обязательным пулом, он покрыт местом)."""
    return [v for v in variants if v.kind in ('processor', 'analyzer', 'generator') and not v.failing
            and v.place != 'b' and v.bodies != 'b']


async def plain(value):
    """Результат → значение модели и вид: `(значение, множество видов чанков)`. Тело читается асинхронно: в ядре
    тестов своп уносит тела с первого байта, и холодный результат — штатное состояние, а не расхождение."""
    kinds = set()

    async def walk(item):
        if isinstance(item, dict):
            return item
        if isinstance(item, list):
            return [await walk(x) for x in item]
        if isinstance(item, TextChunk):
            kinds.add('text')
            return item.text
        kinds.add('binary')
        return bytes(await item.read_all_async()).decode('utf-8')

    return await walk(value), kinds


def as_input(value):
    """Вход-текст для синхронных путей теста (без ядра): только текстовые чанки."""
    if isinstance(value, dict):
        return value
    if isinstance(value, list):
        return [TextChunk(text, type_hint=TEXT[0]) for text in value]
    return TextChunk(value, type_hint=TEXT[0])


async def make_input(kernel, value, form):
    """Вход цепочки заданного вида: текст, бинарный горячий или холодный (тело в своп-файле)."""
    if isinstance(value, dict) or form == 'text':
        return as_input(value)
    if isinstance(value, list):
        return [await make_input(kernel, item, form) for item in value]
    with as_module('tester'):
        chunk = kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(value.encode('utf-8'),
                                                                               type_hint=sessions.BINARY)
    if form == 'cold':
        outcome = await chunk.request_cool_async()
        assert outcome.changed and chunk.temperature == 'cold', outcome
    return chunk


def inputs_for(chain):
    if chain[0].link.role == model.GENERATOR:
        return ({'value': 'seed'},)
    return (LONG, [LONG, LONG[::-1]])


def forms_for(value):
    return ('text',) if isinstance(value, dict) else CHUNK_FORMS


def expected_kind(chain, form):
    """Вид чанков на выходе: генератор отдаёт текст; иначе вид входа сохраняется по всей цепочке."""
    if any(v.link.role == model.GENERATOR for v in chain):
        return 'text'
    return 'text' if form == 'text' else 'binary'


def reads_cold_input(chain, form):
    """Первое звено получает холодный чанк (тело в своп-файле); остальные звенья видят новые горячие чанки."""
    return form == 'cold' and chain[0].link.role != model.GENERATOR


def async_refusal_expected(kernel, chain, form, preferred):
    """Асинхронный запуск упрётся в отказ синхронного тела: первое звено только с синхронным телом читает холодный
    вход — в процессе системы (своп) или во внутрипроцессном «воркере» при теле ссылкой на файл; в настоящем
    процессе-воркере файл читается синхронно, отказа нет."""
    first = chain[0]
    if not reads_cold_input(chain, form) or not first.sync_body_only():
        return False
    if not first.in_pool(preferred):
        return True
    if kernel.settings.multimodal_pool_mode == 'process':
        return False
    return kernel.settings.structural_file_ref_threshold <= len(LONG.encode('utf-8'))


def is_refusal(error):
    """Отказ синхронного тела — как исключение попытки или как ошибка асинхронного запуска с подсказкой."""
    return isinstance(error, SyncAttemptRefusedError) or 'async_session' in str(error)


#: На сколько частей делится полный перебор коротких цепочек (по первому звену): в сумме — тот же перебор, а части
#: раскладываются по шардам CI (`python -m tests --shard K/N`) и не держат один шард на десять минут.
EXHAUSTIVE_PARTS = 8
#: На сколько частей делятся 200 длинных случайных цепочек (по номеру цепочки при том же зерне) — по той же причине:
#: каждая часть заметно короче потолка теста раннера (`DEFAULT_TEST_TIMEOUT`) даже на медленной сборке CI.
LONG_PARTS = 4


class ChainMatrixCase(MultimodalAsyncCase):
    #: Окружение прогона (режим пула, порог тела файлом); подклассы гоняют те же прогоны в другом окружении.
    OVERRIDES = {'multimodal_pool_mode': 'in_process'}

    async def asyncSetUp(self):
        """Отладочный режим asyncio (`IsolatedAsyncioTestCase` включает его по умолчанию) снимает стек на каждую future
        и обратный вызов и сверяет исходники на диске: на десятках тысяч цепочек это половина времени прогона (замер:
        98 с → 44 с на одной выборке). Стенд проверяет смысл цепочек против модели, а не потокобезопасность цикла —
        её ловит отладочный режим остальных тестов, где он включён."""
        await super().asyncSetUp()
        asyncio.get_running_loop().set_debug(False)

    @staticmethod
    def real_processes_mode(kernel):
        return kernel.settings.multimodal_pool_mode == 'process'

    def setup_catalog(self, **overrides):
        settings = dict(self.OVERRIDES)
        settings.update(overrides)
        kernel = self.make_kernel(**settings)
        variants = catalog()
        for variant in variants:
            self.register(kernel, variant.passport())
        return kernel, variants

    async def check(self, kernel, chain, value, failures, *, preferred=None, parameters=None, form='text'):
        """`parameters` — параметры звеньев по именам (переопределяют тег и число элементов потока); `form` — вид
        входного чанка (текст, горячий, холодный)."""
        parameters = parameters or {}
        source = await make_input(kernel, value, form)
        value_tag = (form, value)
        names = tuple(v.name for v in chain)
        links = [v.link._replace(**parameters.get(v.name, {})) for v in chain]
        valid = model.valid(links)
        try:
            built = kernel.multimodal.kernel_build_chain_atomic(names)
        except EffectorChainError as error:
            if valid:
                failures.append(('сборка отвергнута, а допустима', names, value_tag, repr(error)))
            return
        if not valid:
            failures.append(('сборка принята, а недопустима', names, value_tag, ''))
            return
        try:
            expected = model.run(links, value)
        except model.NotSingle:
            expected = model.NotSingle                          # одиночная цепочка без ровно одного результата
        except model.NoResult:
            expected = model.NoResult                           # звено «элемент → элемент» без результата — ошибка
        stream = model.chain_output_stream(links)
        if built.output_stream != stream:
            failures.append(('мощность цепочки', names, value_tag, f'{built.output_stream} != {stream}'))
            return
        sync = all(v.sync_possible(preferred) for v in chain)
        if built.can_run_sync(preferred) != sync:
            failures.append(('can_run_sync', names, value_tag, f'{built.can_run_sync(preferred)} != {sync}'))
        modes = [('async fused', True)]
        if any(a.in_pool(preferred) and b.in_pool(preferred) for a, b in zip(chain, chain[1:])):
            modes.append(('async unfused', False))             # без соседних пуловых звеньев путь тот же
        if sync:
            modes.insert(0, ('try', None))
        refusal = async_refusal_expected(kernel, chain, form, preferred)
        for mode, fuse in modes:
            options = dict(preferred_execution=preferred)
            try:
                if fuse is None:
                    ok, got = (built.try_iterate(source, parameters, **options) if stream
                               else built.try_run(source, parameters, **options))
                    if ok != (not reads_cold_input(chain, form)):
                        failures.append(('try: исход попытки', names, value_tag,
                                         f'удалось={ok}, а холодный вход={reads_cold_input(chain, form)}'))
                    if not ok:
                        continue
                elif stream:
                    got = [item async for item in built.iterate_async(source, parameters, fuse=fuse,
                                                                       **options)]
                else:
                    got = await within(built.run_async(source, parameters, fuse=fuse, **options))
                if refusal:
                    failures.append((f'{mode}: ожидался отказ синхронного тела', names, value_tag, ''))
                    continue
                got, kinds = await plain(got)
                want = expected_kind(chain, form)
                empty = any(p.get('count') == 0 for p in parameters.values())   # пустому потоку вид неоткуда взять
                if kinds and kinds != {want} and not empty:
                    failures.append((f'{mode}: вид результата', names, value_tag, f'{sorted(kinds)} != {want}'))
            except EffectorExecutionError as error:
                if expected is model.NotSingle and 'ожидался один результат' in str(error):
                    continue
                if expected is model.NoResult and 'ни одного результата' in str(error):
                    continue
                if is_refusal(error):
                    if not refusal:
                        failures.append((f'{mode}: отказ синхронного тела, а не ожидался', names, value_tag,
                                         f'{error}'))
                    continue
                failures.append((f'{mode}: исключение', names, value_tag, f'{type(error).__name__}: {error}'))
                continue
            except Exception as error:                         # собираем все расхождения, не обрываясь
                failures.append((f'{mode}: исключение', names, value_tag, f'{type(error).__name__}: {error}'))
                continue
            if expected is model.NoResult:
                failures.append((f'{mode}: звено без результата не дало ошибки', names, value_tag, f'{got!r}'))
                continue
            if got != expected:
                failures.append((f'{mode}: результат', names, value_tag, f'{got!r} != {expected!r}'))

    def report(self, failures, total):
        if not failures:
            return
        groups = {}
        for kind, names, value, detail in failures:
            message = re.sub(r'«[^»]*»', '«…»', detail)
            message = re.sub(r"'[^']*'|\[[^\]]*\]|\{[^}]*\}|\d+", '…', message)[:160]
            groups.setdefault((kind, message), []).append((names, value, detail))
        lines = [f'расхождений: {len(failures)} из {total} цепочек, разных групп: {len(groups)}']
        for (kind, message), cases in sorted(groups.items(), key=lambda item: -len(item[1])):
            shapes = sorted({shape(names, value) for names, value, _ in cases})
            names, value, detail = min(cases, key=lambda case: len(case[0]))
            lines.append(f'  [{len(cases)}] {kind} | {message}\n      форм цепочек: {len(shapes)}, например: '
                         f'{", ".join(shapes[:6])}\n      кратчайший: {names} вход={value!r}\n      {detail[:300]}')
        self.fail('\n'.join(lines))


def shape(names, value):
    """Форма цепочки для группировки: роль, мощность, место звеньев, вид и форма входа."""
    form, value = value if isinstance(value, tuple) else ('text', value)
    parts = []
    for name in names:
        kind, _, card, sync, place, multi = name.split('_')
        parts.append(f'{kind[:3]}.{card}.{sync}{place}{multi}')
    entry = 'struct' if isinstance(value, dict) else 'set' if isinstance(value, list) else 'chunk'
    return f'{entry}/{form}:' + '>'.join(parts)


class ResidueCheck:
    """Инварианты после ошибки посреди цепочки и после досрочной остановки итерации: счётчики работающих эффекторов
    — ноль (удаление не скажет «занят»), выданных аренд нет, остатков объектов в воркерах и истёкших аренд нет."""

    RESIDUE_CODES = ('workers.lease_leftovers', 'workers.lease_expired')

    def residue(self, kernel, before=None):
        """Новые нарушения с момента `before` (снимок `residue_state`); без `before` — все."""
        manager = kernel.multimodal
        running = {e.name for e in manager.kernel_get_effectors_atomic() if manager._running(e)}
        snapshot = manager.pool.debug_snapshot()
        notes = sum(1 for n in kernel.notifications.ring_snapshot() if n.code in self.RESIDUE_CODES)
        old_running, old_notes = before if before is not None else (set(), 0)
        problems = []
        if running - old_running:
            problems.append(f'остались работающими: {sorted(running - old_running)}')
        if snapshot['issued'] or snapshot['keys']:
            problems.append(f'аренды не возвращены: выдано {snapshot["issued"]}, ключей {snapshot["keys"]}')
        if notes > old_notes:
            problems.append(f'оповещений об остатках объектов в воркере: {notes - old_notes}')
        return problems

    def residue_state(self, kernel):
        manager = kernel.multimodal
        running = {e.name for e in manager.kernel_get_effectors_atomic() if manager._running(e)}
        notes = sum(1 for n in kernel.notifications.ring_snapshot() if n.code in self.RESIDUE_CODES)
        return running, notes


class ChainMatrixTest(ChainMatrixCase, ResidueCheck):
    async def short_chains_exhaustive(self, part):
        """Часть `part` из `EXHAUSTIVE_PARTS` полного перебора: цепочки, чей первый класс поведения попадает в часть."""
        kernel, variants = self.setup_catalog(multimodal_pool_max_workers=1)
        classes = behaviour_classes(variants)
        failures, total = [], 0
        for length in (1, 2):
            for chain in itertools.product(classes, repeat=length):
                if classes.index(chain[0]) % EXHAUSTIVE_PARTS != part:
                    continue
                for value in inputs_for(chain):
                    for form in forms_for(value):
                        total += 1
                        await self.check(kernel, chain, value, failures, form=form)
        self.report(failures, total)

    async def test_short_chains_exhaustive_part_0(self):
        await self.short_chains_exhaustive(0)

    async def test_short_chains_exhaustive_part_1(self):
        await self.short_chains_exhaustive(1)

    async def test_short_chains_exhaustive_part_2(self):
        await self.short_chains_exhaustive(2)

    async def test_short_chains_exhaustive_part_3(self):
        await self.short_chains_exhaustive(3)

    async def test_short_chains_exhaustive_part_4(self):
        await self.short_chains_exhaustive(4)

    async def test_short_chains_exhaustive_part_5(self):
        await self.short_chains_exhaustive(5)

    async def test_short_chains_exhaustive_part_6(self):
        await self.short_chains_exhaustive(6)

    async def test_short_chains_exhaustive_part_7(self):
        await self.short_chains_exhaustive(7)

    def test_exhaustive_parts_cover_every_short_chain_once(self):
        classes = behaviour_classes(catalog())
        parts = [classes.index(chain[0]) % EXHAUSTIVE_PARTS
                 for length in (1, 2) for chain in itertools.product(classes, repeat=length)]
        self.assertEqual(set(parts), set(range(EXHAUSTIVE_PARTS)), 'каждая часть непуста, вместе — весь перебор')

    async def long_chains_random_all_kinds(self, part):
        """Часть `part` из `LONG_PARTS`: цепочки с номером, попадающим в часть (зерно и число — прежние)."""
        kernel, variants = self.setup_catalog(multimodal_pool_max_workers=1)
        failures, total = [], 0
        chains = random_chains(variants, world.seeded_random(1011), count=200, lengths=range(3, 11))
        for index, chain in enumerate(chains):
            if index % LONG_PARTS != part:
                continue
            for value in inputs_for(chain):
                for form in forms_for(value):
                    total += 1
                    await self.check(kernel, chain, value, failures, form=form)
        self.report(failures, total)

    async def test_long_chains_random_all_kinds_part_0(self):
        await self.long_chains_random_all_kinds(0)

    async def test_long_chains_random_all_kinds_part_1(self):
        await self.long_chains_random_all_kinds(1)

    async def test_long_chains_random_all_kinds_part_2(self):
        await self.long_chains_random_all_kinds(2)

    async def test_long_chains_random_all_kinds_part_3(self):
        await self.long_chains_random_all_kinds(3)

    async def real_processes(self, workers, count):
        kernel, variants = self.setup_catalog(multimodal_pool_max_workers=workers, multimodal_pool_mode='process')
        failures, total = [], 0
        for chain in random_chains(variants, world.seeded_random(workers), count=count, lengths=range(1, 8)):
            value = inputs_for(chain)[-1]
            for form in forms_for(value):
                total += 1
                await self.check(kernel, chain, value, failures, form=form)
        self.report(failures, total)

    async def test_random_chains_in_real_processes_one_worker(self):
        await self.real_processes(1, 40)

    async def test_random_chains_in_real_processes_two_workers(self):
        await self.real_processes(2, 20)

    async def faults(self, count, **overrides):
        """Отказ звена посреди цепочки: исключение — везде; смерть процесса воркера и зависание дольше таймаута
        задачи — только в настоящих процессах (во внутрипроцессном режиме они убили бы сам тест)."""
        overrides.setdefault('multimodal_pool_task_timeout', 2.0)
        kernel, variants = self.setup_catalog(**overrides)
        modes = ('x', 'd', 't') if self.real_processes_mode(kernel) else ('x',)
        failing = [v for v in variants if v.failing in modes]
        chunky = [v for v in variants if v.link.role == model.CHUNKS and not v.failing]
        rng = world.seeded_random(len(overrides) * 31 + count)
        problems = []
        for _ in range(count):
            chain = [rng.choice(chunky) for _ in range(rng.randint(0, 6))]
            bad = rng.choice(failing)
            chain.insert(rng.randint(0, len(chain)), bad)
            names = tuple(v.name for v in chain)
            built = kernel.multimodal.kernel_build_chain_atomic(names)
            sync = all(v.sync_possible() for v in chain)
            source = await make_input(kernel, LONG, rng.choice(CHUNK_FORMS))
            for mode in (['try'] if sync else []) + ['fused', 'unfused']:
                before = self.residue_state(kernel)
                try:
                    if mode == 'try':
                        ok, _ = built.try_iterate(source) if built.output_stream else built.try_run(source)
                        if not ok:
                            continue                            # честный отказ звена раньше падающего
                    elif built.output_stream:
                        [item async for item in built.iterate_async(source, fuse=mode == 'fused')]
                    else:
                        await within(built.run_async(source, fuse=mode == 'fused'))
                    problems.append((mode, names, 'ошибка звена не дошла до вызывающего'))
                except Exception as error:
                    text = f'{error} {" ".join(getattr(error, "__notes__", ()))}'
                    if is_refusal(error):
                        pass                                    # честный отказ звена раньше падающего
                    elif f'«{bad.name}»' in text:
                        pass
                    elif 'сегмент цепочки' in text and f"'{bad.name}'" in text:
                        problems.append((mode, names, f'объединённый сегмент: виновное звено не названо: '
                                                      f'{type(error).__name__}: {text[:200]}'))
                    else:
                        problems.append((mode, names, f'ошибка не называет звено: {type(error).__name__}: {text[:200]}'))
                for residue in self.residue(kernel, before):
                    problems.append((mode, names, f'после ошибки: {residue}'))
        stops = 0
        for chain in random_chains(variants, rng, count=count, lengths=range(1, 8)):
            names = tuple(v.name for v in chain)
            try:
                built = kernel.multimodal.kernel_build_chain_atomic(names)
            except EffectorChainError:
                continue
            if not built.output_stream:
                continue
            value = await make_input(kernel, inputs_for(chain)[-1], rng.choice(CHUNK_FORMS))
            for fuse in (True, False):                          # синхронная попытка — целиком: остановки у неё нет
                before = self.residue_state(kernel)
                iterator = built.iterate_async(value, fuse=fuse)
                try:
                    await within(iterator.__anext__())
                except StopAsyncIteration:
                    pass
                except Exception as error:
                    if not is_refusal(error):
                        problems.append((f'остановка fuse={fuse}', names, f'{type(error).__name__}: {error}'))
                await iterator.aclose()
                stops += 1
                for residue in self.residue(kernel, before):
                    problems.append((f'остановка fuse={fuse}', names, residue))
        self.assertGreater(stops, 0)
        if problems:
            groups = {}
            for mode, names, detail in problems:
                groups.setdefault(re.sub(r"«[^»]*»|'[^']*'|\d+", '…', detail)[:120], []).append((mode, names, detail))
            self.fail(f'нарушений: {len(problems)}\n' + '\n'.join(
                f'  [{len(cases)}] {head}\n      пример: {min(cases, key=lambda c: len(c[1]))}'
                for head, cases in sorted(groups.items(), key=lambda item: -len(item[1]))))

    async def test_errors_and_early_stop_leave_no_residue(self):
        await self.faults(150, multimodal_pool_max_workers=1)

    async def test_errors_and_early_stop_leave_no_residue_in_real_processes(self):
        await self.faults(25, multimodal_pool_max_workers=1, multimodal_pool_mode='process')

    async def test_parameters_empty_streams_and_preferred_execution(self):
        """Параметры звеньев (тег, число элементов потока, в том числе пустой поток) и `preferred_execution`
        для звеньев «где скажет вызывающий» — во всех режимах."""
        kernel, variants = self.setup_catalog(multimodal_pool_max_workers=1)
        rng = world.seeded_random(2203)
        failures, total = [], 0
        for chain in random_chains(variants, rng, count=150, lengths=range(1, 8)):
            parameters = {v.name: {'tag': f'T{index}', 'count': rng.choice((0, 1, 3))}
                          for index, v in enumerate(chain) if rng.random() < 0.5}
            value = inputs_for(chain)[-1]
            for preferred in (None, 'in_process', 'pool'):
                total += 1
                await self.check(kernel, chain, value, failures, preferred=preferred, parameters=parameters,
                                 form=rng.choice(forms_for(value)))
        self.report(failures, total)

    async def test_setup_between_steps_everywhere(self):
        """Перемотка (`setup` между шагами) доходит до сеанса синхронно и асинхронно, в процессе и в пуле."""
        kernel = self.make_kernel(multimodal_pool_max_workers=1)
        for asynchronous, place in itertools.product((False, True), ('p', 'w')):
            name = f'processor_text_seek_{"a" if asynchronous else "s"}_{place}'
            effector = self.register(kernel, Processor(
                name=name, session=sessions.AsyncSeek if asynchronous else sessions.SyncSeek, types=TEXT,
                output_stream=True, parameters=(Field('start', 'any', default=None),),
                execution=EXECUTION_POOL_ONLY if place == 'w' else EXECUTION_IN_PROCESS_ONLY, max_duration=9.05))
            async with effector.session_async(as_input('10')) as session:
                first = (await within(session.__anext__())).text
                await session.setup_async({'start': 7})
                rest = [chunk.text async for chunk in session]
            self.assertEqual((first, rest), ('кадр 0', ['кадр 7', 'кадр 8', 'кадр 9']), name)
            if effector.can_run_sync():
                with effector.session(as_input('10')) as session:
                    first = next(session).text
                    session.setup({'start': 8})
                    self.assertEqual((first, [chunk.text for chunk in session]), ('кадр 0', ['кадр 8', 'кадр 9']))
        self.assertFalse(self.residue(kernel))

    async def delete_during(self, kernel, chain, target, fuse, finish):
        """Асинхронное удаление звена посреди итерации: не завершается, пока цепочка держит звено; новые запуски
        уже отвергаются; после конца итерации (или остановки) — завершается, звено снято. Синхронная попытка —
        целиком, посреди неё удаление вклиниться не может, поэтому режимы — только асинхронные."""
        built = kernel.multimodal.kernel_build_chain_atomic(tuple(v.name for v in chain))
        iterator = built.iterate_async(as_input('x'), fuse=fuse)
        await within(iterator.__anext__())
        with as_module('demo'):
            deleting = asyncio.ensure_future(kernel.multimodal.kernel_delete_effector_async(target.name))
        # Ожидание удаления — предикат состояния, не сон: ячейка звена закрыта, значит удаление уже встало на ожидание.
        # Цепочка держит звено до конца итерации ниже, поэтому «удаление не завершилось» верно при любых таймингах.
        self.assertTrue(await wait_until_async(lambda: kernel.multimodal.kernel_get_effector_atomic(target.name)._state.closed),
                        'удаление закрыло ячейку занятости звена')
        problems = []
        if deleting.done():
            problems.append('удаление завершилось, пока цепочка держит звено')
        try:
            again = kernel.multimodal.kernel_build_chain_atomic((target.name,))
            await within(again.run_async(as_input('x')) if not again.output_stream
                         else again.iterate_async(as_input('x')).__anext__())
            problems.append('новый запуск удаляемого звена не отвергнут')
        except (EffectorExecutionError, EffectorChainError):
            pass
        if finish:
            [item async for item in iterator]
        else:
            await iterator.aclose()
        await within(deleting)
        if kernel.multimodal.kernel_effector_exists_atomic(target.name):
            problems.append('звено не снято')
        self.register(kernel, target.passport())                  # вернуть каталог для следующих случаев
        return problems

    async def test_async_delete_waits_for_running_chain(self):
        kernel, variants = self.setup_catalog(multimodal_pool_max_workers=1)
        by_name = {v.name: v for v in variants}
        cases = [('processor_text_is_s_p_1', 'processor_text_ii_s_p_1'),
                 ('processor_text_is_s_p_m', 'processor_text_ss_s_p_1', 'analyzer_text_ii_s_p_1'),
                 ('processor_text_is_a_w_1', 'processor_text_ii_a_w_1'),
                 ('processor_text_is_s_w_1', 'processor_text_ss_s_w_m'),
                 ('processor_text_is_a_p_m', 'processor_text_ii_s_w_1', 'processor_text_ss_a_w_1')]
        problems = []
        for names in cases:
            chain = [by_name[name] for name in names]
            for target in chain:
                for fuse, finish in itertools.product((True, False), (True, False)):
                    try:
                        for problem in await self.delete_during(kernel, chain, target, fuse, finish):
                            problems.append((names, target.name, fuse, finish, problem))
                    except Exception as error:                  # собрать все формы, не обрываясь на первой
                        problems.append((names, target.name, fuse, finish, f'{type(error).__name__}: {error}'))
                        if not kernel.multimodal.kernel_effector_exists_atomic(target.name):
                            self.register(kernel, target.passport())
        self.assertFalse(problems, "\n".join(map(str, problems)))
        self.assertFalse(self.residue(kernel))

    async def parallel(self, workers, count, **overrides):
        kernel, variants = self.setup_catalog(multimodal_pool_max_workers=workers, **overrides)
        chains = [c for c in random_chains(variants, world.seeded_random(workers * 7), count=count, lengths=range(1, 7))
                  if model.valid([v.link for v in c])]
        failures = []
        await within(asyncio.gather(*(self.check(kernel, chain, inputs_for(chain)[-1], failures,
                                                 form=forms_for(inputs_for(chain)[-1])[index % 3 if not
                                                                                        isinstance(inputs_for(chain)[-1], dict) else 0])
                                      for index, chain in enumerate(chains))))
        self.report(failures, len(chains))
        self.assertFalse(self.residue(kernel))

    async def test_parallel_chains_on_one_worker(self):
        await self.parallel(1, 30)

    async def test_parallel_chains_in_real_processes(self):
        await self.parallel(2, 16, multimodal_pool_mode='process')


def random_chains(variants, rng, *, count, lengths):
    """Псевдослучайные цепочки: в основном допустимые по позициям, изредка — нарочно недопустимые."""
    variants = [v for v in variants if not v.failing]
    generators = [v for v in variants if v.link.role == model.GENERATOR]
    others = [v for v in variants if v.link.role != model.GENERATOR]
    for _ in range(count):
        length = rng.choice(list(lengths))
        chain = []
        for index in range(length):
            previous = chain[-1] if chain else None
            if rng.random() < 0.05:
                chain.append(rng.choice(variants))
            elif previous is not None and previous.link.role == model.ANALYZER:
                chain.append(rng.choice(generators))
            elif previous is None and rng.random() < 0.2:
                chain.append(rng.choice(generators))
            else:
                chain.append(rng.choice(others))
        yield chain
