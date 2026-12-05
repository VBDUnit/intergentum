# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Гуид-проверка повторных вызовов (арх модуля «Гуид-проверка повторных вызовов», v26.40 / v26.52 — вердикт архитектора:
без кармана, переспрос без состояния).

Условие: отпечаток полного вызова совпал с отпечатком последнего ответа тула в ленте агента, у агента уже были
зацикливания (`loop_incidents_count > 0`), модуль зацикливаний загружен и `[guid_check].enabled`.

Тогда вызов не исполняется и никуда не откладывается: на его месте — вопрос с кодом (`recognizer.confirm_guid` на
ответе, код — случайный, на каждый вопрос новый): «повторяешь осознанно — сначала напиши код, потом вызови снова».
Повторить вызов — задача агента. Проверка при следующем таком же вызове — чтением ленты: после вопроса есть сообщение
агента с этим кодом (подстрока без учёта регистра: модель обернёт в кавычки) — подтверждено, вызов исполняется. Нет —
новый вопрос с новым кодом, а раз агент повторяет вызов, не отвечая, — стук в модуль зацикливаний
(`loop_guard_report_loop`, источник `recognizer_guid_check`): он лечит минуя пороги.

Вопрос, код и отпечаток — в ленте. Ключ отпечатков вызовов с секретами живёт только в памяти: после перезапуска
для такого вызова нужен новый сравнимый ответ."""
import hashlib
import hmac

from kernel.entities.meta import AREA_LOCAL, AREA_SEMILOCAL
from kernel.entities.predicates import MessagePredicate, SearchOptions
from kernel.modules.model import FUNCTION_ASYNC
from kernel.notifications import SEVERITY_INFO
from kernel.serialization import SerializationError, kernel_serialize_value_non_atomic
from modules.recognizer import state, texts
from modules.recognizer.launch import answers
from modules.recognizer.launch.common import FINGERPRINT_KEY, TOOL_KEY

CONFIRM_KEY = 'recognizer.confirm_guid'
COUNT_KEY = 'loop_incidents_count'
LOOP_GUARD = 'loop_guard'
REPORT_FUNCTION = 'loop_guard_report_loop'
SOURCE = 'recognizer_guid_check'
LAST_ANSWER = MessagePredicate(meta_key=TOOL_KEY)
OWN_FEED = SearchOptions(stop_at_start=True)
#: Сколько последних сообщений агента смотреть в поисках кода: ответ кодом стоит сразу перед повтором вызова.
LOOKBACK = 16
#: Байтов случайности на код (128 бит — как у UUID4: совпасть случайно не может).
CODE_BYTES = 16
SECRET_KEY_BYTES = 32
FINGERPRINT_VERSION = 'recognizer.guid_call.v1'


def fingerprint(ctx, links, chain):
    """Имена тулов и полные аргументы звеньев по схеме, включая умолчания и ссылки на вложения."""
    if not state.SETTINGS.guid_check.enabled:
        return None
    records = []
    has_secrets = False
    for link, resolved in zip(links, chain, strict=True):
        arguments = dict(link.arguments + link.defaults)
        has_secrets = has_secrets or any(arg.secret and arg.name in arguments for arg in resolved.tool.arguments)
        values = tuple((name, value if isinstance(value, str) else tuple(
            ('literal', part.source) if part.literal else part.chunk.id.value for part in resolved.chunks[name]))
                       for name, value in sorted(arguments.items()))
        records.append((link.tool, values))
    try:
        payload = kernel_serialize_value_non_atomic((FINGERPRINT_VERSION, tuple(records)))
    except SerializationError:
        return None  # Непредставимые аргументы сами по себе не доказывают повтор.
    if has_secrets:
        if state.GUID_SECRET_KEY is None:
            state.GUID_SECRET_KEY = ctx.kernel_random_bytes_atomic(SECRET_KEY_BYTES)
        return hmac.digest(state.GUID_SECRET_KEY, payload, 'sha256').hex()
    return hashlib.sha256(payload).hexdigest()


def _value(meta, key):
    found, value = meta.find_visible(key)
    return value if found else None


def _text(message):
    return ''.join(chunk.text for chunk in message.chunks_non_atomic() if hasattr(chunk, 'text'))


def asks(turn, tool_name, index, call_id, args_text, fingerprint):
    """Повтор не подтверждён → вопрос с кодом встал на место вызова (и, если это уже не первый вопрос, — стук);
    `True` — вызов не исполнять."""
    ctx = turn.ctx
    if fingerprint is None:
        return False
    if not ctx.kernel_module_exists_atomic(LOOP_GUARD):
        return False
    activity = ctx.kernel_find_activity_atomic(turn.activity_id)
    count = _value(activity.meta, COUNT_KEY) if activity is not None else None
    if not isinstance(count, int) or isinstance(count, bool) or count <= 0:
        return False
    found = ctx.kernel_find_message_ascending_atomic(turn.activity_id, LAST_ANSWER, OWN_FEED)
    if found is None:
        return False
    previous = found[1]
    if previous.meta.try_get(AREA_LOCAL, FINGERPRINT_KEY)[1] != fingerprint:
        return False
    asked = _value(previous.meta, CONFIRM_KEY)
    if isinstance(asked, str) and _confirmed(ctx, turn.activity_id, previous.id, asked):
        return False
    _question(turn, tool_name, index, call_id, args_text, fingerprint)
    if isinstance(asked, str):
        ctx.kernel_spawn_task_non_atomic(_knock, ctx, turn.activity_id, f'{tool_name}:{fingerprint}',
                                         name='recognizer.guid_knock')
    return True


def _confirmed(ctx, agent_id, question_id, code):
    """После вопроса `question_id` агент написал код (своё сообщение, без учёта регистра)."""
    wanted = code.casefold()
    for _activity, message in ctx.kernel_collect_messages_ascending_atomic(
            agent_id, MessagePredicate(author=agent_id), SearchOptions(stop_at_start=True, limit=LOOKBACK)):
        if message.id == question_id:                    # вопрос — тоже от имени агента (ответ на его вызов)
            return False
        if wanted in _text(message).casefold():
            return True
    return False


def _question(turn, tool_name, index, call_id, args_text, fingerprint):
    ctx = turn.ctx
    raw = ctx.kernel_random_bytes_atomic(CODE_BYTES).hex()
    code = f'{raw[:8]}-{raw[8:12]}-{raw[12:16]}-{raw[16:20]}-{raw[20:]}'
    message = answers.refusal(turn.activity_id, tool_name, index, call_id,
                              texts.text('confirm.question', tool=tool_name, code=code))
    message.meta.set(AREA_SEMILOCAL, CONFIRM_KEY, code)
    answers.set_call_details(message, args_text, fingerprint)
    turn.put(message)
    ctx.kernel_notify_atomic(SEVERITY_INFO, 'recognizer.call_refused',
                             f'тул «{tool_name}» не запущен: повтор того же вызова, переспрос с кодом; активность '
                             f'{turn.activity_id.value}')


async def _knock(ctx, agent_id, pattern):
    """Стук в модуль зацикливаний по обязательной процедуре: нет модуля или договор другой — молча нечего (проверка и
    так спит без него)."""
    if not ctx.kernel_module_exists_atomic(LOOP_GUARD):
        return
    functions = {info.name: info for info in ctx.kernel_get_module_public_functions_atomic(LOOP_GUARD)}
    info = functions.get(REPORT_FUNCTION)
    if info is None or info.function_class != FUNCTION_ASYNC:
        return
    if not ctx.kernel_activity_exists_atomic(agent_id):
        return
    await ctx.kernel_call_module_function_async(LOOP_GUARD, REPORT_FUNCTION, agent_id, pattern, SOURCE, 'confirmed')
