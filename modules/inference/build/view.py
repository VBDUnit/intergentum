# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Чтение снимка ленты для сборки (арх §7.1): мета сообщения — по имени ключа в любой видимой области (писатели ключей
разные: `type` — глобальный, `answer` — полулокальный распознавателя, `inference.field` — полулокальный инференса);
слот — канон 110 §1 в проекции инференса (0 чанков + `answer`); текст чанков — по формам политики конвертации
(арх §7.3; `conversion/prepare.py`), без формы — текстовый как есть, бинарный полной ссылкой.

Содержимое реплики — строка, если вложений нет (запрос текстовой модели байт в байт прежний), иначе список частей:
`{'type': 'text', 'text'}` и нативные вложения `{'type': <семейство типа — image, audio…>, 'media_type', 'data',
'name', 'label'}`; соседние тексты склеиваются переводом строки."""

from kernel.entities.chunks import BinaryChunk
from kernel.entities.identifiers import custom_tail
from kernel.entities.message import ChunkStub
from kernel.entities.meta import AREA_SEMILOCAL
from modules.inference.conversion.prepare import FORM_DROP, FORM_NATIVE, FORM_STUB, attachment_label

ANSWER_KEY = 'answer'
TYPE_KEY = 'type'
HIDDEN_KEY = 'inference.hidden'
OVERRIDE_KEY = 'inference.author_override'
#: Подпись отправителя (ТЗ контракта вызова §3.1): `inference.from` — подпись вместо автора (пересылка — кто умер,
#: распознаватель — «разбор вызовов»); `inference.hide_from` на сообщении или на авторе — без подписи (окно: человек).
FROM_KEY = 'inference.from'
HIDE_FROM_KEY = 'inference.hide_from'
FIELD_KEY = 'inference.field'
CALL_ID_KEY = 'inference.call_id'
SIGNATURE_KEY = 'inference.signature'
STAMP_KEY = 'inference.provider_stamp'
RECOGNIZER_TOOL_KEY = 'recognizer.tool'
RECOGNIZER_ARGS_KEY = 'recognizer.args'
RECOGNIZER_CALL_ID_KEY = 'recognizer.call_id'
RECOGNIZER_REFUSED_KEY = 'recognizer.refused'
#: Ответ оборван (М-5) и паспорт ответа — ключи записи ответа (`pipeline/answer.py`); сборщик читает их для
#: `continuation`.
INTERRUPTED_KEY = 'inference.interrupted'
USAGE_KEY = 'inference.usage'
FIELD_CONTENT = 'content'
FIELD_THINKING = 'thinking'
FIELD_TOOL_CALLS = 'tool_calls'


def is_originals(pairs):
    return any(key.area == AREA_SEMILOCAL and key.owner == 'compress' and key.name == 'compress.old_chunks'
               and value is True for key, value in pairs)


def meta(message):
    """Мета снимка сообщения словарём «имя → значение» (видимые вызывающему пары)."""
    return {key.name: value for key, value in message.meta}


def chunk_value(chunk, name):
    """Значение ключа меты чанка по имени (любая видимая область) либо `None`."""
    found, value = chunk.meta.find_visible(name)
    return value if found else None


def author(message, values=None):
    """Автор сообщения так, как его видит инференс (вердикт Р26 20.10): `inference.author_override` затеняет поле
    автора; пометки нет — поле автора. `values` — мета снимка (`meta`); без неё — живое сообщение."""
    override = message.meta.find_visible(OVERRIDE_KEY)[1] if values is None else values.get(OVERRIDE_KEY)
    return override if isinstance(override, str) and override else message.author


def is_own(message, agent_id, values=None):
    """Автор (затенённый) — сам агент: поле автора либо пометка с id агента текстом."""
    perceived = author(message, values)
    return perceived == agent_id.value if isinstance(perceived, str) else perceived == agent_id


def is_slot(message, values=None):
    values = meta(message) if values is None else values
    return not message.chunks and values.get(ANSWER_KEY) is True


def _label(chunk, filename):
    label = attachment_label(chunk)
    if filename and custom_tail(chunk.id) is not None:
        return f'{label}\nfilename: {chunk.visible_name}'
    return label


def chunk_text(chunk, forms=None, *, filename=False):
    """Текст в запросе строится по исходному чанку сообщения, даже если его преобразовали для доставки."""
    form = forms.get(str(chunk.id)) if forms else None
    binary = isinstance(chunk, (BinaryChunk, ChunkStub))
    named_text = not binary and chunk.custom_tail is not None
    if form is None:
        if binary:
            return _label(chunk, filename)
        return _label(chunk, filename) + '\n' + chunk.text if named_text else chunk.text
    if form.kind == FORM_DROP:
        return None
    if form.kind in (FORM_NATIVE, FORM_STUB):
        text = _label(chunk, filename)
    elif binary or named_text:
        text = '\n'.join(filter(None, (_label(chunk, filename), form.text)))
    else:
        text = form.text
    return form.note + '\n' + text if form.note else text


def plain_text(message, forms=None):
    """Текст сообщения: чанки подряд, разделитель — перевод строки; нативные вложения — ссылкой."""
    return '\n'.join(text for text in (chunk_text(chunk, forms) for chunk in message.chunks) if text is not None)


def content(message, forms=None, *, filenames=False):
    """Содержимое реплики «мира»: строка без нативных вложений, иначе список частей. Бинарный чанк в тексте — его
    ссылка на своём месте (арх §7.4, инвариант для всех семейств: имя ставит сборка, не адаптер); нативное
    вложение — частью сразу за подписью."""
    parts = []
    texts = []
    for chunk in message.chunks:
        form = forms.get(str(chunk.id)) if forms else None
        if form is not None and form.kind == FORM_NATIVE:
            texts.append(chunk_text(chunk, forms, filename=filenames))
            parts.append({'type': 'text', 'text': '\n'.join(texts)})
            texts = []
            parts.append({'type': form.media_type.split('/', 1)[0], 'media_type': form.media_type, 'data': form.data,
                          'name': form.name, 'label': _label(chunk, filenames)})
            continue
        text = chunk_text(chunk, forms, filename=filenames)
        if text is not None:
            texts.append(text)
    if not parts:
        return '\n'.join(texts)
    if texts:
        parts.append({'type': 'text', 'text': '\n'.join(texts)})
    return parts


def split_attachments(content):
    """Содержимое → `(текст, вложения)`: текст — тексты частей (подписи вложений уже стоят на своих местах); вложения —
    части той же формы «подпись, затем вложение», что у `content` (арх §7.4).
    Строка — `(строка, [])`."""
    if isinstance(content, str):
        return content, []
    text = '\n'.join(part['text'] for part in content if part['type'] == 'text')
    attachments = []
    for part in content:
        if part['type'] != 'text':
            attachments += [{'type': 'text', 'text': part['label']}, part]
    return text, attachments


def joined(first, second, glue='\n\n'):
    """Склейка двух содержимых реплики (строк или списков частей)."""
    if isinstance(first, str) and isinstance(second, str):
        return first + glue + second
    head = [{'type': 'text', 'text': first}] if isinstance(first, str) else list(first)
    tail = [{'type': 'text', 'text': second}] if isinstance(second, str) else list(second)
    if head and tail and head[-1]['type'] == 'text' and tail[0]['type'] == 'text':
        return head[:-1] + [{'type': 'text', 'text': head[-1]['text'] + glue + tail[0]['text']}] + tail[1:]
    return head + tail
