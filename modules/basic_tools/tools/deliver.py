# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Общая доставка (арх §7, ТЗ 2.6 §2.3) и тулы на ней: `send_message`, `send_message_interroom`, `cancel_wait`.

Письмо (решения архитектора 24.10 и 27.10; решение владельца 03.11, ТЗ контракта вызова §3.2): у `send_message` и
межкомнатного близнеца текст адресату собирает тул — текст, дальше варианты ответа, если даны; строки «от:» нет —
отправителя подписывает инференс по автору сообщения. Мета `letter` модуля (полулокальная: пишет только модуль) —
`{from, variants, sender_line}`, по ней письмо узнаёт `basic_tools_read_letter` (`sender_line=False` — письмо без
строки «от:»; у писем до 03.11 ключа нет). Писать родителю и потомкам — тем же `send_message`: куда можно, решают
права (ограничения «мой предок» / «мой потомок»).

`inference.hide_from` (Г): у отправителя он стоит (окно — пишет человек) → тот же ключ на каждом сообщении доставки,
и в этом мире, и в дальнем (флаг едет в нагрузке запроса: там отправителя не найти). Квитанция ответа (ТЗ §5) —
сколько знаков и строк дошло, начало и конец текста.

Доставка — одна функция: сообщение от имени вызвавшего (автор — эмиттер тула) с ровно `import=activity`, отметка
`tool_state` в собственную ленту, обе одной атомарной операцией (`kernel_add_multi_messages_atomic`) — либо обе, либо
ни одной; смерть адресата между проверкой и вставкой ловит сама операция. Отказы по вине вызвавшего — текстом ответа,
исключение — только баг тела. Проверки содержимого у модуля нет (вердикт 19.10): модуль безопасности, когда появится,
накладывает вето синхронным обработчиком события «перед» добавления сообщения — базовые тулы о нём не знают."""
from kernel.activities.errors import ActivityNotFoundError
from kernel.channels import RequestError
from kernel.entities.activity import ToolActivity
from kernel.entities.chunks import BinaryChunk, TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from kernel.notifications import SEVERITY_INFO
from modules.basic_tools import state
from modules.basic_tools import texts
from modules.basic_tools.common import (MODULE, OPERATOR_KEY, argument, find, in_my_room, kind_of, mark, me,
                                            message_text, own_marks, parse_id, parse_positive)

WAIT_TOOLS = ('wait_activity', 'wait_agent', 'wait_tool')
DELIVER_KIND = 'basic_tools.deliver'
CANCEL_WORD = '/cancel'
IMPORT_KEY = 'import'
IMPORT_VALUE = 'activity'
#: Полулокальный ключ меты письма почтовых тулов: `{from: id, variants: [...], sender_line: False}`; писатель — только
#: этот модуль.
LETTER_KEY = 'letter'
#: Поле письма «первая строка текста — «от:»»: новые письма — `False`, у писем до 03.11 поля нет (строка есть).
SENDER_LINE_FIELD = 'sender_line'
#: Не подписывать отправителя (ТЗ контракта вызова §3): глобальный ключ на активности-отправителе и на сообщении.
HIDE_FROM_KEY = 'inference.hide_from'
#: Письмо — не «последнее слово» адресата (решение владельца 06.11, трасса `clove` §1): пересылка берёт последнее
#: сообщение ленты без этой метки, а письмо, пришедшее агенту последним, ответом агента не является.
NO_FORWARD_KEY = 'no_forward'
#: Сколько знаков начала и конца текста показывает квитанция; текст не длиннее двух таких — целиком.
RECEIPT_EDGE = 40
#: Чем квитанция показывает перевод строки внутри цитаты.
RECEIPT_NEWLINE = '⏎'

TEXT_ARGUMENT = argument('text', 'текст в начале сообщения', 'text at the start of the message', optional=True)
CHUNKS_ARGUMENT = argument(
    'chunks', 'текстовые и двоичные части сообщения по порядку, из ленты и родословной внутри комнаты',
    'ordered text and binary parts of the message from the feed and lineage inside the room', kind='chunks', optional=True)
VARIANTS_ARGUMENT = argument('variants', 'варианты ответа, по одному на строку — адресат увидит их списком',
                             'answer options, one per line — the recipient sees them as a list', optional=True)


def sender_hidden(author_id):
    """Стоит ли на активности-отправителе этого мира `inference.hide_from = true`; не найден здесь — `False` (дальний
    мир узнаёт флаг из нагрузки запроса)."""
    author = find(author_id)
    return author is not None and author.meta.find_visible(HIDE_FROM_KEY)[1] is True


def build_message(author_id, text, chunks, variants=None, *, hidden=None):
    """Сообщение доставки: текст и/или чанки по ссылке, автор — явно, мета — `import=activity` и `no_forward`. `variants` — не `None`:
    письмо — текст, варианты; мета `letter`. `hidden` — флаг `inference.hide_from` отправителя; `None` — спросить
    активность-отправителя в этом мире."""
    if variants is not None:
        text = letter_text(text, variants)
    parts = ((TextChunk(text),) if text else ()) + tuple(chunks or ())
    message = Message(parts, author=author_id)
    message.meta.set(AREA_GLOBAL, IMPORT_KEY, IMPORT_VALUE)
    message.meta.set(AREA_GLOBAL, NO_FORWARD_KEY, True)
    if sender_hidden(author_id) if hidden is None else hidden:
        message.meta.set(AREA_GLOBAL, HIDE_FROM_KEY, True)
    if variants is not None:
        message.meta.set(AREA_SEMILOCAL, LETTER_KEY, {'from': author_id.value, 'variants': list(variants),
                                                      SENDER_LINE_FIELD: False})
    return message


def letter_text(text, variants):
    """Текст письма: текст (если есть), «варианты ответа:» и нумерованный список (если есть)."""
    lines = []
    if text:
        lines.append(text)
    if variants:
        if lines:
            lines.append('')
        lines.append(texts.text('letter_variants'))
        lines += [f'{number}. {variant}' for number, variant in enumerate(variants, 1)]
    return '\n'.join(lines)


def _quoted(part):
    return part.replace('\n', RECEIPT_NEWLINE)


def receipt(text, chunks):
    """Квитанция по всему письму: текстовые части по порядку, число двоичных вложений."""
    parts = [text] if text else []
    parts.extend(chunk.text for chunk in chunks if isinstance(chunk, TextChunk) and chunk.text)
    text = '\n'.join(parts)
    out = ''
    if text:
        if len(text) <= 2 * RECEIPT_EDGE:
            shown = texts.text('receipt_whole', text=_quoted(text))
        else:
            shown = texts.text('receipt_edges', head=_quoted(text[:RECEIPT_EDGE]), tail=_quoted(text[-RECEIPT_EDGE:]))
        out += texts.text('receipt_size', chars=len(text), lines=text.count('\n') + 1) + shown
    attachments = sum(isinstance(chunk, BinaryChunk) for chunk in chunks)
    if attachments:
        out += texts.text('receipt_chunks', count=attachments)
    return out


def parse_variants(value):
    """Аргумент `variants` → кортеж вариантов: по одному на строку, пустые строки пропускаются."""
    return tuple(line.strip() for line in (value or '').splitlines() if line.strip())


def deliver(me_activity, target, text, chunks, *, extra_meta=(), variants=None):
    """Доставить `target` от имени вызвавшего и отметить в своей ленте одной операцией → `(id сообщения, None)` либо
    `(None, текст отказа)`; `variants` — не `None`: письмо (`build_message`)."""
    if not text and not chunks:
        return None, texts.refusal('no_content')
    message = build_message(me_activity.emitter_id, text, chunks, variants)
    for area, key, value in extra_meta:
        message.meta.set(area, key, value)
    note = mark(me_activity, texts.text('mark_delivered', target=target.id.value, message='…'))
    try:
        ids = state.CTX.kernel_add_multi_messages_atomic(((target.id, message), (me_activity.id, note)))
    except ActivityNotFoundError:
        return None, texts.refusal('gone', target=target.id.value)
    return ids[0], None


def delivered_before(me_activity):
    """Рестарт со сверкой (арх §7): отметка в собственной ленте есть — доставка состоялась, повтора нет."""
    return bool(own_marks(me_activity))


def resolve_target(me_activity, target_text, *, check_room=True):
    """Адресат по тексту id: живой, в своей комнате (если проверяется) → `(активность, None)` / `(None, отказ)`."""
    target_id, refusal = parse_id(target_text)
    if refusal is not None:
        return None, refusal
    target = find(target_id)
    if target is None:
        return None, texts.refusal('gone', target=target_id.value)
    if check_room and not in_my_room(me_activity, target):
        return None, texts.refusal('outside', target=target_id.value)
    return target, None


# --- send_message ---

async def send_message(target_activity_id, text=None, chunks=(), variants=None):
    me_activity = me()
    if delivered_before(me_activity):
        return texts.text('delivered_before')
    target, refusal = resolve_target(me_activity, target_activity_id)
    if refusal is not None:
        return refusal
    options = parse_variants(variants)
    message_id, refusal = deliver(me_activity, target, text, chunks, variants=options)
    if refusal is not None:
        return refusal
    return texts.text('delivered', target=target.id.value, message=message_id.value) + receipt(letter_text(text, options),
                                                                                                chunks)


SEND_MESSAGE = dict(
    name='send_message',
    description={'ru': 'Чтобы ответить другому агенту или отправить ему вопрос, статус либо результат, вызови '
                       'send_message. При ответе агенту из строки «От:» / «From:» передай его точный ID в '
                       'target_activity_id, если право разрешает этого адресата. Обычная реплика остаётся в твоей ленте. '
                       'Тул пишет от твоего имени в ленту разрешённой активности своей комнаты и возвращает квитанцию '
                       'при доставке. Можно дать варианты ответа. Для другой комнаты нужен тул _interroom.',
                 'en': 'Call send_message to reply to another agent or send them a question, status update, or result. '
                       'When replying to an agent named on the "From:" or "От:" line, pass their exact ID as '
                       'target_activity_id if your permissions allow that recipient. A plain reply stays in your own '
                       'feed. This tool writes to an allowed activity in your room on your behalf and returns a delivery '
                       'receipt on success. '
                       'You can offer answer options. For another room, use an _interroom tool.'},
    arguments=(argument('target_activity_id',
                        'точный ID разрешённой живой активности своей комнаты. Укажи известный ID напрямую',
                        'exact ID of an allowed live activity in your room. Pass the known ID directly'),
               TEXT_ARGUMENT, CHUNKS_ARGUMENT, VARIANTS_ARGUMENT),
    required=True, default_timeout=95)


# --- send_message_interroom ---

def deliver_payload(target_id, author_id, text, chunks, variants, *, hidden):
    """Нагрузка запроса `basic_tools.deliver`: адресат и автор текстом, содержимое (чанки едут телами в 078), варианты
    письма, флаг `inference.hide_from` отправителя (в дальнем мире его активности нет)."""
    return {'target': target_id.value, 'author': author_id.value, 'text': text or '', 'chunks': tuple(chunks or ()),
            'variants': list(variants), 'hidden': bool(hidden)}


def delivered_somewhere(outcome):
    """Доставил ли хоть один мир по переписи ответов."""
    return any(isinstance(reply, dict) and reply.get('found') for reply in outcome.replies.values())


def delivery_answer(outcome, target_id, seconds):
    """Ответ тула по переписи ответов миров: доставлено в мире X / ни в одном мире / к сроку ответили не все."""
    errors = []
    for world, reply in outcome.replies.items():
        name = world.text if hasattr(world, 'text') else str(world)
        if isinstance(reply, dict) and reply.get('found'):
            return texts.text('delivered_world', world=name, details=f'{target_id.value}:{reply.get("message")}')
        if not isinstance(reply, dict):
            errors.append(texts.text('world_error', world=name, error=reply))
    if errors:
        return texts.refusal('not_anywhere', target=target_id.value) + '; ' + '; '.join(errors)
    silent = [str(source) for source in outcome.missing] + ([f'+{outcome.pending}'] if outcome.pending else [])
    if silent:
        state.CTX.kernel_notify_atomic(SEVERITY_INFO, 'basic_tools.delivery_timeout',
                                       f'доставка {target_id.value}: к сроку {seconds} с не ответили {", ".join(silent)}')
        return texts.text('worlds_silent', target=target_id.value, seconds=seconds, silent=', '.join(silent))
    return texts.refusal('not_anywhere', target=target_id.value)


async def send_message_interroom(target_activity_id, text=None, chunks=(), variants=None, wait_ack_sec=None):
    me_activity = me()
    options = parse_variants(variants)
    seconds, refusal = parse_positive('wait_ack_sec', wait_ack_sec, state.SETTINGS.interroom.reply_timeout_sec)
    if refusal is not None:
        return refusal
    if not text and not chunks:
        return texts.refusal('no_content')
    target_id, refusal = parse_id(target_activity_id)
    if refusal is not None:
        return refusal
    target = find(target_id)
    if target is not None:
        message_id, refusal = deliver(me_activity, target, text, chunks, variants=options)
        if refusal is not None:
            return refusal
        return texts.text('delivered_local', target=target.id.value, message=message_id.value) + receipt(
            letter_text(text, options), chunks)
    payload = deliver_payload(target_id, me_activity.emitter_id, text, chunks, options,
                              hidden=sender_hidden(me_activity.emitter_id))
    try:
        outcome = await state.CTX.kernel_request_module_async(DELIVER_KIND, payload, scope='tree', deadline=seconds)
    except RequestError as error:
        return texts.refusal('request_refused', error=error)
    answer = delivery_answer(outcome, target_id, seconds)
    return answer + receipt(letter_text(text, options), chunks) if delivered_somewhere(outcome) else answer


SEND_MESSAGE_INTERROOM = dict(
    name='send_message_interroom',
    description={'ru': 'Межкомнатная отправка: сообщение активности любой комнаты любого мира дерева от твоего имени '
                       '(адресат увидит, от кого; можно дать варианты ответа); ответ — по переписи ответов миров.',
                 'en': 'Inter-room send: a message to an activity of any room of any world of the tree on your behalf '
                       '(the recipient sees who it is from; you may give answer options); the answer follows the census '
                       'of the worlds\' replies.'},
    arguments=(argument('target_activity_id', 'id активности в любом мире дерева', 'id of an activity in any world of the tree'),
               TEXT_ARGUMENT, CHUNKS_ARGUMENT, VARIANTS_ARGUMENT,
               argument('wait_ack_sec', 'сколько секунд ждать ответов миров о доставке',
                        'how many seconds to wait for the worlds to answer about the delivery', optional=True)),
    required=False, external=True, meta=(('only_direct_resolution', True),), default_timeout=300)


# --- cancel_wait ---

def waits_of(me_activity, target):
    """Ожидания этого модуля, которым адресована отмена: сам адресат-ожидание либо все живые ожидания комнаты,
    вызванные адресатом (В16)."""
    if isinstance(target, ToolActivity) and target.tool_owner == MODULE and target.tool_name in WAIT_TOOLS:
        return (target,)
    out = []
    for running in state.CTX.kernel_get_running_tools_atomic():
        if running.owner != MODULE or running.tool_name not in WAIT_TOOLS or running.room_id != me_activity.room_id:
            continue
        waiting = find(running.activity_id)
        if waiting is not None and waiting.emitter_id == target.id:
            out.append(waiting)
    return tuple(out)


async def cancel_wait(target_activity_id, reason=None):
    me_activity = me()
    if delivered_before(me_activity):
        return texts.text('delivered_before')
    target, refusal = resolve_target(me_activity, target_activity_id)
    if refusal is not None:
        return refusal
    waits = waits_of(me_activity, target)
    if not waits:
        return texts.refusal('not_a_wait', target=target.id.value)
    text = CANCEL_WORD + (f' {reason}' if reason else '')
    delivered = []
    for waiting in waits:
        message_id, refusal = deliver(me_activity, waiting, text, (), extra_meta=((AREA_SEMILOCAL, OPERATOR_KEY, True),))
        if refusal is not None:
            return refusal
        delivered.append(waiting.id.value)
    return texts.text('cancel_delivered', targets=', '.join(delivered))


CANCEL_WAIT = dict(
    name='cancel_wait',
    description={'ru': 'Прервать чужое ожидание (wait_activity / wait_agent / wait_tool) в своей комнате: по id самого '
                       'ожидания или по id вызвавшей его активности.',
                 'en': 'Interrupt another wait (wait_activity / wait_agent / wait_tool) in your room: by the id of the '
                       'wait itself or by the id of the activity that started it.'},
    arguments=(argument('target_activity_id', 'id ожидания или вызвавшего его', 'id of the wait or of its caller'),
               argument('reason', 'причина — уезжает в результат прерванного ожидания',
                        'reason — delivered into the result of the interrupted wait', optional=True)),
    required=True, default_timeout=95)


TOOLS = ((SEND_MESSAGE, send_message), (SEND_MESSAGE_INTERROOM, send_message_interroom), (CANCEL_WAIT, cancel_wait))

__all__ = ('TOOLS', 'deliver', 'build_message', 'kind_of', 'message_text')
