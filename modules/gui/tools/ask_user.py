# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тул `ask_user` (решение владельца 28.10): спросить человека и дождаться ответа.

Состояние — в собственной ленте тула. Тело кладёт туда вопрос: текст (его видит и чат — запасной вид ноды) и
полулокальную мету модуля gui `gui.ask` = `{question, variants}` — по ней вид ноды (`.gui/tool_views/ask_user`) рисует
вопрос и кнопки вариантов. Человек отвечает из окна — сообщением в ленту этого тула (кнопкой вида или полем чата; окно
пишет его своим `send_message`). Тело ждёт первое сообщение в своей ленте от активности интерфейса (решение владельца
09.11: ответ — только от окна; агент, которому можно писать в эту ленту, ответить за человека не может), кладёт ответ в
мету вопроса (`answer`: вид показывает, что ответ дан) и возвращает его агенту.

Спрашивавшего (эмиттера) больше нет — вопрос снят, тело уходит. Итог (ответ, срок вышел, снят) тело отдаёт ещё и
утверждению `user_confirmed`, если спрашивает проверка перед запуском тула (эмиттер — инструментальная активность;
`assertions/user_confirmed.py`).

Перед вопросом тул просит внимания к своей ноде: выдаёт себе право на свой же тул `set_attention` через модуль
ролей и печатает его вызов в свою ленту (`set_attention(blink = true, icon = question)`) — окно мигает нодой вопроса и
показывает у края экрана знак вопроса, когда она за краем. Тул умер — окно внимания больше не показывает (мета мёртвой
активности окну не нужна).

Вечного ожидания нет: `[ask_user].timeout_s`; не дождались — честный ответ «человек не ответил». Ожидание — квантами
секундомера ядра с проверкой ленты: побудку даёт синхронный обработчик «сообщение добавлено» (`handlers/ask.py`), квант
страхует. После вливания снимка тело встаёт заново (рестарт) и вопрос второй раз не кладёт: он уже в ленте."""
from kernel.activities.errors import ActivityNotFoundError
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_SEMILOCAL
from kernel.modules import FUNCTION_ATOMIC
from kernel.tools import ToolArgument
from sync.async_floor import AsyncManualResetEvent
from sync.base import running_loop_or_none

from modules.gui import state
from modules.gui import texts
from modules.gui.lib import ask_variants
from modules.gui.assertions import user_confirmed

NAME = 'ask_user'
#: Тул активности интерфейса: только её сообщение — ответ человека.
WINDOW_TOOL = 'launch_gui'
GROUP = 'gui'
MODULE = 'gui'
ASK_KEY = 'gui.ask'
#: Слот ответа распознавателя под напечатанным вызовом (мета `answer`) — не ответ человека.
SLOT_KEY = 'answer'
ATTENTION = 'set_attention'
QUANTUM_S = 5
BASIC_TOOLS = 'basic_tools'
READ_LETTER = 'basic_tools_read_letter'


class Waiter:
    """Ждущее тело: своя активность, событие побудки (будит обработчик из потока цикла)."""

    __slots__ = ('activity_id', 'loop', 'event')

    def __init__(self, activity_id):
        self.activity_id = activity_id
        self.loop = running_loop_or_none()
        self.event = AsyncManualResetEvent(name='gui.ask_user')

    def wake(self):
        if self.loop is not None:
            self.event.set_from_thread(self.loop)
        else:
            self.event.set()


def _ask_meta(message):
    """Мета вопроса у снимка сообщения (пары ключ → значение)."""
    for key, value in message.meta:
        if key.area == AREA_SEMILOCAL and key.owner == MODULE and key.name == ASK_KEY and isinstance(value, dict):
            return value
    return None


def _text_of(message):
    """Ответ человека: письмо почтового тула — текст без строки «от:» (публичная функция базовых тулов по обязательной
    процедуре); иначе — текст сообщения как есть."""
    ctx = state.CTX
    if ctx.kernel_module_exists_atomic(BASIC_TOOLS) and any(
            info.name == READ_LETTER and info.function_class == FUNCTION_ATOMIC
            for info in ctx.kernel_get_module_public_functions_atomic(BASIC_TOOLS)):
        letter = ctx.kernel_call_module_function_atomic(BASIC_TOOLS, READ_LETTER, message)
        if letter is not None:
            return str(letter.get('text') or '').strip()
    return ''.join(chunk.text for chunk in message.chunks if hasattr(chunk, 'text')).strip()


def _question_text(question, variants):
    lines = [question]
    if variants:
        lines.append(texts.text('ask_variants'))
        lines += [f'{index}. {variant}' for index, variant in enumerate(variants, 1)]
    return '\n'.join(lines)


def _from_window(author):
    """Автор — активность интерфейса (тул `launch_gui`): ответ человека из окна. Её уже нет — не ответ."""
    if author is None:
        return False
    try:
        return getattr(state.CTX.kernel_get_activity_info_atomic(author), 'tool_name', None) == WINDOW_TOOL
    except ActivityNotFoundError:
        return False


def _find(me_id):
    """Вопрос и первый ответ окна в своей ленте (снимком): `(вопрос | None, ответ | None)`."""
    question = answer = None
    for message in state.CTX.kernel_get_feed_snapshot_non_atomic(me_id).messages:
        if question is None:
            if message.author == me_id and _ask_meta(message) is not None:
                question = message
            continue
        if (message.author != me_id and not any(key.name == SLOT_KEY for key, _ in message.meta)
                and _from_window(message.author)):
            answer = message
            break
    return question, answer


def _mark_answered(me_id, question, text):
    """Ответ — в мету вопроса (живое сообщение ленты): вид показывает его вместо кнопок."""
    for message in state.CTX.kernel_get_feed_messages_non_atomic(me_id):
        if message.id == question.id:
            message.meta.set(AREA_SEMILOCAL, ASK_KEY, dict(_ask_meta(question) or {}, answer=text))
            return


async def _ask_attention(ctx, me_id):
    """Попросить внимания к своей ноде (тул `set_attention`, значок «вопрос»): право на тул себе — через модуль ролей,
    как GUI выдаёт права себе (`server/rights.py`; автор права — эмиттер, получатель им быть не может), затем вызов
    печатается в свою ленту и его запускает распознаватель. Модуля ролей нет — права нет, вызов не печатается: вопрос
    остаётся, только без мигания."""
    from modules.gui.server import rights
    if not ctx.kernel_tool_exists_atomic(ATTENTION):
        return
    granted = await rights.grant_tools(ctx, me_id, (ATTENTION,), strong=True)
    if not granted:
        return
    text = ctx.kernel_generate_tool_call_text_atomic(ATTENTION, (('blink', 'true'), ('icon', 'question')))
    ctx.kernel_add_message_atomic(me_id, Message((TextChunk(text),), author=me_id))


async def body(question, variants=None):
    ctx = state.CTX
    me = ctx.kernel_get_current_activity_atomic()
    question = str(question or '').strip()
    if not question:
        return texts.refusal('ask_empty')
    waiter = Waiter(me.id)
    state.ASK_WAITERS.set(me.id, waiter)
    try:
        asked, answer = _find(me.id)
        if asked is None:
            try:
                options = ask_variants.parse(variants)
            except ask_variants.InvalidVariants:
                return texts.refusal('ask_bad_variants', limit=state.SETTINGS.ask_user.max_variants_chars)
            await _ask_attention(ctx, me.id)
            message = Message((TextChunk(_question_text(question, options)),), author=me.id)
            message.meta.set(AREA_SEMILOCAL, ASK_KEY, {'question': question, 'variants': options})
            me.feed.add_message_atomic(message)
            asked, answer = _find(me.id)
        stopwatch = ctx.kernel_create_stopwatch_atomic(state.SETTINGS.ask_user.timeout_s)
        while answer is None:
            if stopwatch.expired:
                seconds = int(state.SETTINGS.ask_user.timeout_s)
                user_confirmed.publish(me.emitter_id, (user_confirmed.TIMEOUT, seconds))
                return texts.text('ask_timeout', seconds=seconds)
            if ctx.kernel_find_activity_atomic(me.emitter_id) is None:
                user_confirmed.publish(me.emitter_id, (user_confirmed.DROPPED,))
                return texts.text('ask_dropped')
            quantum = ctx.kernel_create_stopwatch_atomic(QUANTUM_S)
            if await quantum.wait_async(waiter.event):
                waiter.event.clear()
            asked, answer = _find(me.id)
        text = _text_of(answer)
        if asked is not None:
            _mark_answered(me.id, asked, text)
        user_confirmed.publish(me.emitter_id, (user_confirmed.ANSWER, text))
        return texts.text('ask_answer', answer=text)
    finally:
        state.ASK_WAITERS.update_or_remove(me.id, lambda found, value: (found and value is not waiter, value))


def descriptor(settings):
    return dict(
        name=NAME,
        description={
            'ru': 'Спросить человека и дождаться ответа. Вопрос появляется в окне интерфейса; варианты ответа — '
                  'кнопками, человек может ответить и своими словами. Ответ — текст человека.',
            'en': 'Ask the human and wait for the answer. The question appears in the interface window; answer '
                  'variants are buttons, the human may also answer in their own words. The answer is the human\'s text.'},
        arguments=(
            ToolArgument('question', 'text', {'ru': 'вопрос человеку', 'en': 'the question to the human'}),
            ToolArgument('variants', 'text', {'ru': 'варианты по строкам или списком, например ["Да", "Нет"] (JSON, YAML, TOML, XML, кортеж)',
                                              'en': 'one choice per line or a list, e.g. ["Yes", "No"] (JSON, YAML, TOML, XML, tuple)'}, optional=True),
        ),
        group=GROUP, required=False, external=True,
        default_timeout=settings.ask_user.timeout_s + 60)


TOOLS = ((NAME, descriptor, body),)
