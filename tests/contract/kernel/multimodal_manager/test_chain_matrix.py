# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Комбинаторный стенд цепочек (ТЗ 1.11г §1 п.21–24): цепочки собираются из каталога эффекторов по всем осям —
вид (кодировщик, декодировщик, конвертер, обработчик, анализатор, генератор), мощность звена (элемент/поток на входе
и выходе), синхронный или асинхронный сеанс, исполнение в процессе или в пуле, один чанк или набор чанков на выходе,
длина от одного звена до длинных — и каждая исполняется во всех режимах (синхронно, где можно; асинхронно с
объединением пуловых звеньев и без). Результат сверяется с эталонной моделью (`matrix_model`). Расхождения не
обрывают прогон: собираются все и печатаются группами — по ним ищется причина, а не первый симптом.

Короткие цепочки (1–2 звена) перебираются полностью по классам поведения; длинные — псевдослучайно с фиксированным
зерном (детерминированно). Пул — внутрипроцессный (та же укладка через границу, без процессов — для скорости
перебора) с потолком в один воркер; отдельный прогон — настоящие процессы."""
import itertools
import random
import re

from kernel.entities.chunks import TextChunk
from kernel.multimodal import (EXECUTION_IN_PROCESS_ONLY, EXECUTION_POOL_ONLY, Analyzer, Converter, Decoder,
                               EffectorChainError, Encoder, Field, Generator, Processor)
from tests.contract.kernel.multimodal_manager import matrix_model as model
from tests.contract.kernel.multimodal_manager import matrix_sessions as sessions
from tests.contract.kernel.multimodal_manager._support import MultimodalAsyncCase, within

TEXT = ('text/plain',)
CHUNK_KINDS = ('processor', 'converter', 'encoder', 'decoder')
POOL_ONLY_KINDS = ('encoder', 'decoder')


class Variant:
    """Вариант звена каталога: паспорт и его модель."""

    def __init__(self, kind, card, asynchronous, pooled, multi):
        self.kind, self.card, self.asynchronous, self.pooled, self.multi = kind, card, asynchronous, pooled, multi
        role = model.ANALYZER if kind == 'analyzer' else model.GENERATOR if kind == 'generator' else model.CHUNKS
        code = f'{card}_{"a" if asynchronous else "s"}_{"w" if pooled else "p"}_{"m" if multi else "1"}'
        self.name = f'{kind}_text_{code}'
        self.link = model.Link(role, card, f'{kind[:2].upper()}{code.replace("_", "")}', 2, multi)

    @property
    def synchronous_in_process(self):
        return not self.asynchronous and not self.pooled

    def passport(self):
        link = self.link
        common = dict(name=self.name, session=sessions.AsyncLink if self.asynchronous else sessions.SyncLink,
                      parameters=(Field('role', 'str', default=link.role), Field('card', 'str', default=link.card),
                                  Field('tag', 'str', default=link.tag), Field('count', 'int', default=link.count),
                                  Field('multi', 'bool', default=link.multi)),
                      execution=EXECUTION_POOL_ONLY if self.pooled else EXECUTION_IN_PROCESS_ONLY,
                      input_stream=model.input_stream(link), output_stream=model.output_stream(link))
        if self.kind == 'processor':
            return Processor(types=TEXT, **common)
        if self.kind == 'converter':
            return Converter(pairs={TEXT[0]: TEXT[0]}, **common)
        if self.kind == 'encoder':
            return Encoder(input_types=TEXT, output_types=TEXT, lossless_compression=False, lossy_compression=False,
                           **common)
        if self.kind == 'decoder':
            return Decoder(input_types=TEXT, output_types=TEXT, **common)
        if self.kind == 'analyzer':
            return Analyzer(input_types=TEXT, **common)
        return Generator(output_types=TEXT, **common)


def catalog():
    """Все варианты: виды × мощности × синхронность × место × набор чанков (у анализатора набора нет)."""
    variants = []
    for kind in CHUNK_KINDS + ('analyzer', 'generator'):
        places = (True,) if kind in POOL_ONLY_KINDS else (False, True)
        multis = (False,) if kind == 'analyzer' else (False, True)
        for card, asynchronous, pooled, multi in itertools.product(model.CARDS, (False, True), places, multis):
            variants.append(Variant(kind, card, asynchronous, pooled, multi))
    return variants


def behaviour_classes(variants):
    """Классы поведения для полного перебора: роль × мощность × синхронность × место × набор (вид чанкового звена —
    обработчик: кодеки отличаются лишь обязательным пулом, он покрыт местом)."""
    return [v for v in variants if v.kind in ('processor', 'analyzer', 'generator')]


def plain(value):
    if isinstance(value, dict):
        return value
    if isinstance(value, list):
        return [plain(item) for item in value]
    return value.text


def as_input(value):
    if isinstance(value, dict):
        return value
    if isinstance(value, list):
        return [TextChunk(text, type_hint=TEXT[0]) for text in value]
    return TextChunk(value, type_hint=TEXT[0])


def inputs_for(chain):
    if chain[0].link.role == model.GENERATOR:
        return ({'value': 'seed'},)
    return ('x', ['x', 'y'])


class ChainMatrixCase(MultimodalAsyncCase):
    def setup_catalog(self, **overrides):
        kernel = self.make_kernel(**overrides)
        variants = catalog()
        for variant in variants:
            self.register(kernel, variant.passport())
        return kernel, variants

    async def check(self, kernel, chain, value, failures):
        names = tuple(v.name for v in chain)
        links = [v.link for v in chain]
        valid = model.valid(links)
        try:
            built = kernel.multimodal.kernel_build_chain_atomic(names)
        except EffectorChainError as error:
            if valid:
                failures.append(('сборка отвергнута, а допустима', names, value, repr(error)))
            return
        if not valid:
            failures.append(('сборка принята, а недопустима', names, value, ''))
            return
        expected = model.run(links, value)
        stream = model.chain_output_stream(links)
        if built.output_stream != stream:
            failures.append(('мощность цепочки', names, value, f'{built.output_stream} != {stream}'))
            return
        sync = all(v.synchronous_in_process for v in chain)
        if built.can_run_sync() != sync:
            failures.append(('can_run_sync', names, value, f'{built.can_run_sync()} != {sync}'))
        modes = [('async fused', True)]
        if any(a.pooled and b.pooled for a, b in zip(chain, chain[1:])):
            modes.append(('async unfused', False))             # без соседних пуловых звеньев путь тот же
        if sync:
            modes.insert(0, ('sync', None))
        for mode, fuse in modes:
            try:
                if fuse is None:
                    got = (list(built.iterate(as_input(value))) if stream else built.run(as_input(value)))
                elif stream:
                    got = [item async for item in built.iterate_async(as_input(value), fuse=fuse)]
                else:
                    got = await within(built.run_async(as_input(value), fuse=fuse))
                got = plain(got)
            except Exception as error:                         # собираем все расхождения, не обрываясь
                failures.append((f'{mode}: исключение', names, value, f'{type(error).__name__}: {error}'))
                continue
            if got != expected:
                failures.append((f'{mode}: результат', names, value, f'{got!r} != {expected!r}'))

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
    """Форма цепочки для группировки: роль, мощность, место звеньев и вид входа."""
    parts = []
    for name in names:
        kind, _, card, sync, place, multi = name.split('_')
        parts.append(f'{kind[:3]}.{card}.{sync}{place}{multi}')
    entry = 'struct' if isinstance(value, dict) else 'set' if isinstance(value, list) else 'chunk'
    return f'{entry}:' + '>'.join(parts)


class ChainMatrixTest(ChainMatrixCase):
    async def test_short_chains_exhaustive(self):
        kernel, variants = self.setup_catalog(multimodal_pool_mode='in_process', multimodal_pool_max_workers=1)
        classes = behaviour_classes(variants)
        failures, total = [], 0
        for length in (1, 2):
            for chain in itertools.product(classes, repeat=length):
                for value in inputs_for(chain):
                    total += 1
                    await self.check(kernel, chain, value, failures)
        self.report(failures, total)

    async def test_long_chains_random_all_kinds(self):
        kernel, variants = self.setup_catalog(multimodal_pool_mode='in_process', multimodal_pool_max_workers=1)
        failures, total = [], 0
        for chain in random_chains(variants, random.Random(1011), count=200, lengths=range(3, 11)):
            for value in inputs_for(chain):
                total += 1
                await self.check(kernel, chain, value, failures)
        self.report(failures, total)

    async def real_processes(self, workers, count):
        kernel, variants = self.setup_catalog(multimodal_pool_max_workers=workers)
        failures, total = [], 0
        for chain in random_chains(variants, random.Random(workers), count=count, lengths=range(1, 8)):
            total += 1
            await self.check(kernel, chain, inputs_for(chain)[-1], failures)
        self.report(failures, total)

    async def test_random_chains_in_real_processes_one_worker(self):
        await self.real_processes(1, 40)

    async def test_random_chains_in_real_processes_two_workers(self):
        await self.real_processes(2, 20)


def random_chains(variants, rng, *, count, lengths):
    """Псевдослучайные цепочки: в основном допустимые по позициям, изредка — нарочно недопустимые."""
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
