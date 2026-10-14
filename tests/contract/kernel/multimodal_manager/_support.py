# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора contract-тестов менеджера мультимодальности (ТЗ 1.11г §4). Ядро — то же, что у тестов пула воркеров;
эффекторы регистрирует модуль `demo` (идентичность из контекста). Пул менеджера гасится после каждого теста.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
from kernel.multimodal import EXECUTION_POOL_ONLY, Analyzer, Decoder, Field, Processor
from tests._support.waiting import CHILD_DEADLINE, within
from tests.contract.kernel.transport_075._support import TransportAsyncContractCase, as_module

__all__ = ['MultimodalAsyncCase', 'as_module', 'within', 'SAMPLES', 'CHILD_DEADLINE']

SAMPLES = 'tests.contract.kernel.multimodal_manager.samples'


class MultimodalAsyncCase(TransportAsyncContractCase):
    def make_kernel(self, **overrides):
        kernel = self.make_transport_kernel(**overrides)
        self.addAsyncCleanup(self._shutdown_pool, kernel)
        return kernel

    @staticmethod
    async def _shutdown_pool(kernel):
        await within(kernel.multimodal.shutdown_pool_async(emergency=True))

    @staticmethod
    def register(kernel, effector, module='demo'):
        with as_module(module):
            return kernel.multimodal.kernel_register_effector_atomic(effector)

    @staticmethod
    def text(value, hint='text/plain'):
        from kernel.entities.chunks import TextChunk
        return TextChunk(value, type_hint=hint)

    def decoder(self, name='decoder_test_packed', session=None, **kwargs):
        from tests.contract.kernel.multimodal_manager import samples
        kwargs.setdefault('max_duration', 9.05)
        return Decoder(name=name, session=session or samples.FakeDecoder, input_types=('test/packed',),
                       output_types=('test/raw',), execution=EXECUTION_POOL_ONLY, **kwargs)

    def analyzer(self, name='analyzer_test_size', session=None, **kwargs):
        from tests.contract.kernel.multimodal_manager import samples
        kwargs.setdefault('input_types', ('test/raw',))
        kwargs.setdefault('max_duration', 9.05)
        return Analyzer(name=name, session=session or samples.SizeAnalyzer, **kwargs)

    def gated_analyzer(self, name='analyzer_test_gated', **kwargs):
        """Анализатор, который в пуле держится на воротах теста (`samples.Gated`): параметры — каталог и тег ворот."""
        from tests.contract.kernel.multimodal_manager import samples
        return self.analyzer(name, session=samples.Gated, execution=EXECUTION_POOL_ONLY,
                             parameters=(Field('directory', 'str'), Field('tag', 'str')), **kwargs)

    @staticmethod
    def gate(directory, tag):
        """Параметры запуска `samples.Gated` с воротами `tag`."""
        return {'directory': directory, 'tag': tag}

    def processor(self, name='processor_text_upper', session=None, **kwargs):
        from tests.contract.kernel.multimodal_manager import samples
        from kernel.multimodal import Field
        kwargs.setdefault('types', ('text/plain',))
        kwargs.setdefault('max_duration', 9.05)
        kwargs.setdefault('parameters', (Field('suffix', 'str', default=''),))
        return Processor(name=name, session=session or samples.Upper, **kwargs)
