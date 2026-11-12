# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Закрытие размышления (`FORCE_CLOSE_THINK`, П2 канона «Think-операции»; приложение 2, §8.5–§8.6; решение владельца
12.11 №3 — там, где провайдер умеет продолжать полуответ, иначе пломба).

Генерация уже оборвана (шаг `abort` перед ним). Ответ агента, застрявший в размышлении, правится и доделывается:
1. размышление обрезается: точный повтор — до конца первого вхождения; дальше — до конца фразы последней финализации
   («the answer is…», «итак, ответ…» — маркеры банка): модель уже приходила к ответу, всё после — круги;
2. начатый в размышлении вызов тула не режется посередине — размышление кончается до его начала (канон: «никогда не
   форсить внутри начавшегося текстового вызова тула»; начало ищет распознаватель, `recognizer_find_call_start`);
3. инференс доделывает ответ (`inference_continue_generation`), начав поле ответа мостиком из банка: «хватит думать —
   отвечаю» без слов переключения (иначе мостик сам запустит новый виток, §8.6.3).

Применимо, только если поле ответа ещё пусто (размышление не закрыто) и модель агента умеет продолжать
(`continuation` у `inference_get_provider_for`); иначе — замена `fallback` (короткая пломба). Фиксированного
резерва токенов на ответ нет: лимит ответа агента — регулировка инференса, и правка её ради одного продолжения
поменяла бы агента навсегда (вопрос архитектору в отчёте)."""
from kernel.activities import ContentComparison, MessageNotFoundError
from kernel.modules.model import FUNCTION_NON_ATOMIC
from modules.loop_guard import state, texts
from modules.loop_guard.detectors.base import FIELD_THINKING, StreamTarget
from modules.loop_guard.markers import FINALIZE
from modules.loop_guard.treatments.base import INFERENCE, Treatment

RECOGNIZER = 'recognizer'
PROVIDER_FUNCTION = 'inference_get_provider_for'
CONTINUE_FUNCTION = 'inference_continue_generation'
CALL_START_FUNCTION = 'recognizer_find_call_start'
FIELD_KEY = 'inference.field'
SAME_CHUNKS = ContentComparison(identity=True)
#: Хвост поля, в котором ищется повтор: потолок детектора повторений ядра.
TAIL_CHARS = 8192
#: Знаки конца фразы: обрезка по финализации идёт до конца её фразы, не до конца маркера.
SENTENCE_ENDS = '.!?\n'


class ForceCloseThink(Treatment):
    name = 'force_close_think'
    needs = (INFERENCE,)
    fallback = 'fill_text_s'
    badge = 'restart'

    def missing(self, cure):
        absent = super().missing(cure)
        if absent:
            return absent
        functions = _functions(cure.ctx, INFERENCE)
        if functions.get(PROVIDER_FUNCTION) != FUNCTION_NON_ATOMIC \
                or functions.get(CONTINUE_FUNCTION) != FUNCTION_NON_ATOMIC:
            return 'продолжения полуответа у модуля инференса'
        if not isinstance(cure.verdict.target, StreamTarget) or _thinking(cure) is None:
            return 'открытого размышления в ответе'
        picked = cure.ctx.kernel_call_module_function_non_atomic(INFERENCE, PROVIDER_FUNCTION, cure.agent_id)
        if not isinstance(picked, dict) or not picked.get('continuation'):
            return 'продолжения полуответа у модели агента'
        return ''

    async def apply(self, cure, step):
        ctx = cure.ctx
        found = _thinking(cure)
        if found is None:
            return                                       # ответ ушёл (удалён, дописан) — закрывать нечего
        message, chunks, index = found
        text = chunks[index].text
        cut = _cut(ctx, text, cure.verdict.target.period)
        if cut < len(text):
            new = list(chunks)
            new[index] = ctx.kernel_copy_chunk_atomic(chunks[index], content=text[:cut])
            exchanged, _current = ctx.kernel_compare_exchange_message_content_atomic(
                cure.agent_id, message.id, tuple(new), chunks, comparison=SAME_CHUNKS)
            if not exchanged:
                return                                   # ответ поменялся под нами — не наш ход
        _index, bridge = texts.choose('bridge', cure.used_before + tuple(cure.used))
        ctx.kernel_call_module_function_non_atomic(INFERENCE, CONTINUE_FUNCTION, cure.agent_id, message.id, bridge)


def _functions(ctx, module):
    return {info.name: info.function_class for info in ctx.kernel_get_module_public_functions_atomic(module)}


def _field(chunk):
    found, value = chunk.meta.find_visible(FIELD_KEY)
    return value if found and isinstance(value, str) else None


def _thinking(cure):
    """Ответ с открытым размышлением → `(сообщение, чанки, номер чанка размышления)` или `None`: ответа нет, в нём
    нет размышления или поле ответа уже начато (размышление закрыто моделью)."""
    try:
        message = cure.ctx.kernel_get_message_atomic(cure.agent_id, cure.verdict.target.message_id)
    except MessageNotFoundError:
        return None
    chunks = message.chunks_non_atomic()
    index = None
    for number, chunk in enumerate(chunks):
        if not hasattr(chunk, 'text'):
            continue
        if _field(chunk) == FIELD_THINKING:
            index = number
        elif chunk.text.strip():
            return None
    return None if index is None else (message, chunks, index)


def _cut(ctx, text, period):
    """Где кончить размышление: повтор — после первого вхождения; финализация — конец её фразы; начатый вызов тула —
    до него."""
    cut = len(text)
    if period:
        repetition = ctx.kernel_find_repetition_atomic(text[-TAIL_CHARS:], period, 2)
        if repetition is not None:
            cut = len(text) - repetition.length + repetition.period
    finals = [end for _start, end, kind in state.MARKERS.events(text, 0, cut) if kind == FINALIZE]
    if finals:
        ends = [text.find(mark, finals[-1], cut) for mark in SENTENCE_ENDS]
        ends = [end for end in ends if end >= 0]
        cut = min(ends) + 1 if ends else cut
    if ctx.kernel_module_exists_atomic(RECOGNIZER) \
            and _functions(ctx, RECOGNIZER).get(CALL_START_FUNCTION) == FUNCTION_NON_ATOMIC:
        start = ctx.kernel_call_module_function_non_atomic(RECOGNIZER, CALL_START_FUNCTION, text[:cut])
        if isinstance(start, int) and 0 <= start < cut:
            cut = start
    return cut
