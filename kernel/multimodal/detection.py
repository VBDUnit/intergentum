# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Распознавание типа контента менеджером (концепт 043 «Конвенция наличия простых анализаторов», арх 043 §7а; решение
владельца 23.10, канон v26.74).

Менеджер опрашивает живые анализаторы с именем по маске `analyzer_*_is_content`, принимающие чанк, и выбирает ответ:
подсказка с форматом (`семейство/формат`) побеждает подсказку-семейство того же семейства; спор разных форматов решает
расширение, если оно есть ровно у одного; не решилось — честная неоднозначность со списком кандидатов, без угадывания.

Ответ анализатора — `{'value': подсказка, 'extensions': [...]}` или отказ; у отказа четыре равноправные формы: `False`,
`None`, `{'value': False}`, `{'value': None}`. Любой другой ответ — отказ этого анализатора с оповещением (не молча);
исключение — отказ этого анализатора и доклад воронкой 080 классом ошибки эффектора с модулем-владельцем (тело
исполнитель уже доложил на своей границе — повторного доклада нет, `report_boundary` узнаёт метку). Строгий режим
воронки — исключение идёт вызывающему.

Результат кешируется в служебной обвязке бинарного чанка (общей для чанков одного блока — содержимое то же): ключ —
круг опроса (синхронные или все), поколение реестра эффекторов и расширение; регистрация или снятие эффектора обесценивает кеш без ручного сброса.
Текстовые чанки — по первому потребителю: пока «не распознано».
"""
import dataclasses

from kernel.entities.chunks import TextChunk
from kernel.errors.boundary import report_boundary
from kernel.errors.kinds import ErrorKind
from kernel.multimodal.effectors import accepts_input, is_recognizer, is_refusal
from kernel.multimodal.errors import EffectorInputError
from kernel.multimodal.contracts import chunk_type
from kernel.notifications import SEVERITY_WARNING

CACHE_PREFIX = 'multimodal.content_type'
#: Круг опроса в ключе кеша: неатомарная форма слышит только синхронных, асинхронная — всех.
SCOPE_SYNC = 'sync'
SCOPE_ALL = 'all'


@dataclasses.dataclass(frozen=True, slots=True)
class ContentTypeCandidate:
    """Ответ одного анализатора: подсказка типа, его расширения (без точки, без учёта регистра), имя анализатора."""

    content_type: str
    extensions: tuple
    analyzer: str


@dataclasses.dataclass(frozen=True, slots=True)
class ContentTypeDetection:
    """Итог распознавания: подсказка или `None` (не распознан или неоднозначен), все ответившие, неоднозначность."""

    content_type: str | None
    candidates: tuple
    ambiguous: bool


NOT_RECOGNIZED = ContentTypeDetection(None, (), False)


def normalize_extension(extension):
    """Расширение для сравнения: без ведущей точки, без учёта регистра; пустое или не строка — `None`."""
    if not isinstance(extension, str):
        return None
    extension = extension.strip().lstrip('.').casefold()
    return extension or None


def _family(content_type):
    return content_type.split('/', 1)[0]


def choose(candidates, extension):
    """Выбор среди ответивших (арх 043 §7а) → `ContentTypeDetection`."""
    if not candidates:
        return NOT_RECOGNIZED
    types = {candidate.content_type for candidate in candidates}
    formats = {kind for kind in types if '/' in kind}
    # Семейство уступает формату своего семейства; семейство без формата остаётся спорить наравне.
    remaining = formats | {kind for kind in types - formats if all(_family(other) != kind for other in formats)}
    if len(remaining) == 1:
        return ContentTypeDetection(next(iter(remaining)), candidates, False)
    if extension is not None:
        matching = {candidate.content_type for candidate in candidates
                    if candidate.content_type in remaining and extension in candidate.extensions}
        if len(matching) == 1:
            return ContentTypeDetection(next(iter(matching)), candidates, False)
    return ContentTypeDetection(None, candidates, True)


class ContentTypeDetector:
    """Распознавание типа менеджера; живёт у менеджера (`manager.detection`), как функции токенов."""

    def __init__(self, manager):
        self._manager = manager

    def _key(self, extension, scope):
        return CACHE_PREFIX, scope, self._manager.generation.get(), extension

    def _recognizers(self, chunk):
        hint = chunk_type(chunk)
        found = []
        for effector in self._manager.kernel_get_effectors_atomic():
            if effector.is_alive and is_recognizer(effector) and accepts_input(effector, hint, False):
                found.append(effector)
        return sorted(found, key=lambda effector: effector.name.casefold())

    @staticmethod
    def _cached(chunk, keys):
        """Итог из кеша чанка по первому найденному из `keys`: круг «все» годится и неатомарной форме (он полнее),
        «синхронные» асинхронной — нет."""
        for key in keys:
            found, value = chunk.caches.try_get(key)
            if found:
                return value
        return None

    def _failed(self, effector, error):
        """Исключение анализатора: отказ этого анализатора и доклад (тело уже доложено исполнителем — метка);
        снятый на ходу анализатор просто не ответил; отказ по вине входа (`EffectorInputError`) — тихий отказ, не
        поломка; строгий режим воронки — исключение вызывающему."""
        if not effector.is_alive or isinstance(error, EffectorInputError):
            return
        if not report_boundary(self._manager._kernel, error, ErrorKind.EFFECTOR_ERROR, culprit=effector.owner,
                               where=f'эффектор «{effector.name}»'):
            raise error

    def _candidate(self, effector, answer):
        """Ответ анализатора → кандидат или `None` (отказ); мусорный ответ — отказ с оповещением."""
        if is_refusal(answer):
            return None
        value = answer.get('value')            # не отказ — значит словарь: голыми исполнитель пропускает только отказы
        extensions = answer.get('extensions', ())
        if (isinstance(value, str) and value.strip() and isinstance(extensions, (list, tuple))
                and all(isinstance(item, str) for item in extensions)):
            normalized = tuple(dict.fromkeys(filter(None, map(normalize_extension, extensions))))
            return ContentTypeCandidate(value.strip().casefold(), normalized, effector.name)
        self._manager._notify(SEVERITY_WARNING, 'multimodal.content_type_bad_answer',
                              f'анализатор распознавания «{effector.name}» модуля «{effector.owner}» ответил '
                              f'{answer!r}: ожидается {{"value": подсказка, "extensions": [...]}} или отказ — '
                              f'считаю отказом')
        return None

    def _finish(self, chunk, key, extension, candidates):
        result = choose(tuple(candidates), extension)
        chunk.caches.set(key, result)
        return result

    def detect(self, chunk, extension=None):
        """Неатомарная форма: только анализаторы, отвечающие синхронно; отказ попытки — «не ответил»."""
        if isinstance(chunk, TextChunk):
            return NOT_RECOGNIZED
        extension = normalize_extension(extension)
        key = self._key(extension, SCOPE_SYNC)
        cached = self._cached(chunk, (self._key(extension, SCOPE_ALL), key))
        if cached is not None:
            return cached
        candidates = []
        for effector in self._recognizers(chunk):
            try:
                ok, answer = effector.try_invoke(chunk)
            except Exception as error:  # граница чужого кода: отказ этого анализатора, доклад — в _failed
                self._failed(effector, error)
                continue
            if ok:
                candidate = self._candidate(effector, answer)
                if candidate is not None:
                    candidates.append(candidate)
        return self._finish(chunk, key, extension, candidates)

    async def detect_async(self, chunk, extension=None):
        """Асинхронная форма: все анализаторы, по очереди (шапка мгновенна — параллелить нечего)."""
        if isinstance(chunk, TextChunk):
            return NOT_RECOGNIZED
        extension = normalize_extension(extension)
        key = self._key(extension, SCOPE_ALL)
        cached = self._cached(chunk, (key,))
        if cached is not None:
            return cached
        candidates = []
        for effector in self._recognizers(chunk):
            try:
                answer = await effector.invoke_async(chunk)
            except Exception as error:  # граница чужого кода: отказ этого анализатора, доклад — в _failed
                self._failed(effector, error)
                continue
            candidate = self._candidate(effector, answer)
            if candidate is not None:
                candidates.append(candidate)
        return self._finish(chunk, key, extension, candidates)
