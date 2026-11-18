# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Общее у эффекторов модуля (арх §9): предок пуловых сеансов, пределы времени, схемы.

Разбор, извлечение и сборка архивов — только в пуле воркеров (`pool_only`): чужой формат и тяжёлый счёт изолированы,
упавший разбор не роняет процесс системы и не держит его цикл событий. В процессе системы — только распознавание по
шапке и цена в контексте. Сеансы — сторона без ядра: класс находят по пути и процесс системы, и воркер.

Вход всех эффекторов модуля — любой бинарный чанк (`UNIVERSAL_BINARY`): архив узнаётся по байтам, а подсказка у
вложенного архива, вынутого из другого, — «двоичные данные» (решение владельца 28.10, В2). Так матрёшка вскрывается
нашими же эффекторами без копии чанка с другой подсказкой. Не архив — честный отказ кодом `not_archive`."""
from kernel.multimodal import END_OF_STREAM, AsyncEffectorSession, AsyncSingleShotSession, EffectorInputError, Field, Schema

#: Пределы времени в худшем случае на типовой машине, секунды (арх 043 «Предел времени»): шапка — доли секунды;
#: оглавление и распаковка большого архива на чистом Python (RAR LZ ~2 МБ/с, PPMd ~0,1 МБ/с) — минуты.
HEAD_DURATION = 4.97
LIST_DURATION = 119.0
UNPACK_DURATION = 599.0
#: Ответ анализаторов модуля: значение и код ожидаемого отказа (`engine.Refusal`) с подробностью.
ANSWER = Schema((Field('value', 'any'), Field('error', 'any', default=None), Field('detail', 'str', default='')))
PASSWORD = Field('password', 'str', default='')


#: Разделитель кода и подробности в тексте `EffectorInputError` конвертеров модуля.
CODE_SEPARATOR = ': '


def input_refusal(refusal):
    """`engine.Refusal` → штатный отказ ядра с текстом `код: подробность` (код — первое слово до разделителя)."""
    return EffectorInputError(refusal.code + (CODE_SEPARATOR + refusal.detail if refusal.detail else ''))


def refusal_code(text):
    """Код отказа из текста `EffectorInputError` конвертера модуля → `(код, подробность)`."""
    code, _, detail = text.partition(CODE_SEPARATOR)
    return code, detail


class ArchiveSession(AsyncSingleShotSession):
    """Предок пуловых сеансов модуля: открыть архив из чанка и отдать работу `run(архив, параметры)`; ожидаемый
    отказ — структура с кодом (у анализаторов) либо штатный отказ ядра `EffectorInputError` (у конвертеров; решение
    владельца 06.11): вход негодный — не архив, пароль, битые данные, слишком тяжело, — эффектор цел, граница ядра его
    не докладывает. Текст — `код: подробность` (`input_refusal`): тулы модуля читают код и пишут агенту слова."""

    #: Анализатор отдаёт отказ структурой; конвертер — исключением (у него выход — чанки).
    STRUCTURED = True

    async def process(self, input, parameters):
        from modules.archives import engine
        try:
            archive = engine.open_chunk(input, parameters.get('password'))
            try:
                return engine.guarded(self.run, archive, parameters)
            finally:
                archive.close()
        except engine.Refusal as refusal:
            if not self.STRUCTURED:
                raise input_refusal(refusal) from refusal
            return {'value': None, 'error': refusal.code, 'detail': refusal.detail}

    def run(self, archive, parameters):
        raise NotImplementedError(f'{type(self).__name__}: run is not defined')


class ArchiveStepsSession(AsyncEffectorSession):
    """Пошаговая обработка на одной аренде воркера. Итератор владеет открытым архивом."""

    async def setup(self, parameters):
        if hasattr(self, 'iterator'):
            self.iterator.close()
        self.iterator = self.iterate(parameters)

    def iterate(self, parameters):
        from modules.archives import engine
        with engine.open_chunk(self.input, parameters.get('password')) as archive:
            yield from self.steps(archive, parameters)

    async def next(self):
        from modules.archives import engine
        try:
            return engine.guarded(next, self.iterator, END_OF_STREAM)
        except engine.Refusal as refusal:
            return self.refused(refusal)

    async def close(self):
        if hasattr(self, 'iterator'):
            self.iterator.close()

    def refused(self, refusal):
        raise input_refusal(refusal) from refusal
