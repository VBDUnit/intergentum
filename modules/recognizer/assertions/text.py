# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Утверждение над текстом и его вложениями (арх модуля §11, канон v26.177; ТЗ «finish_task возвращает вложения» §1а):
recognizer.text_names_attached — в тексте названы только приложенные доступные вложения.

Корень — словарь {value: текст, attachments: чанки} (в праве uses: [attachments]). Для полных ID
используется тот же поиск бинарных чанков, что в аргументах тула. Короткие имена, распознанные в тексте,
проверяются по видимому имени, явно указанные ID — по идентичности выбранного чанка.
Обычные слова и файловые имена, для которых в этой области нет вложения, ограничение пропускает."""
from kernel.entities.chunks import Chunk, binary_attachment_reference_value
from modules.recognizer import state
from modules.recognizer.launch import attachments as named

VALUE = 'value'
ATTACHMENTS = 'attachments'
#: Расширение имени вложения — латинские буквы и цифры (видимое имя чанка, арх 005).
_EXTENSION = frozenset('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789')
#: Что отрезается по краям слова: кавычки, обратные кавычки, скобки и знаки препинания конца предложения.
_EDGES = '`\'"«»“”„()[]{}<>,;:!?.'


def _names_in(text):
    """Слова текста, похожие на имя вложения, в порядке появления, без повторов."""
    out = []
    previous = ''
    for word in text.split():
        word = word.strip(_EDGES)
        if previous == 'attachment' and word.casefold().startswith('id='):
            word = 'attachment ' + word
        if (_name_like(word) or binary_attachment_reference_value(word) is not None) and word not in out:
            out.append(word)
        previous = word.casefold()
    return out


def _name_like(word):
    """Без слешей, с точкой и расширением из латинских букв и цифр, с непустым началом."""
    if '/' in word or '\\' in word:
        return False
    stem, dot, extension = word.rpartition('.')
    return bool(dot and stem and extension) and all(letter in _EXTENSION for letter in extension)


def _attached(value):
    """Приложенные чанки из необязательного аргумента."""
    if isinstance(value, Chunk):
        value = (value,)
    if not isinstance(value, tuple):
        return ()
    return tuple(chunk for chunk in value if isinstance(chunk, Chunk))


def text_names_attached(argument, ctx):
    if not isinstance(argument, dict) or not isinstance(argument.get(VALUE), str):
        return ctx.text('корень — не словарь с текстом value (в праве нужно uses: [attachments])',
                        'the root is not a dictionary with the text value (the right needs uses: [attachments])')
    if ctx.caller is None:
        return ctx.text('нет вызывающего: вложения искать не у кого',
                        'there is no caller: there is no one to look for attachments at')
    attached = _attached(argument.get(ATTACHMENTS))
    visible_names = {chunk.visible_name for chunk in attached}
    identifiers = {chunk.id for chunk in attached}
    for name in _names_in(argument[VALUE]):
        reference = binary_attachment_reference_value(name)
        if reference is None:
            if name in visible_names:
                continue
            chunk = named.find_by_name(state.CTX, ctx.caller, name)
        else:
            try:
                chunk = named.find_reference(state.CTX, ctx.caller, name, reference)
            except named.AmbiguousAttachmentId:
                return ctx.text(f'текст ссылается на неоднозначный ID вложения {reference}',
                                f'the text names an ambiguous attachment ID {reference}')
        if chunk is not None and chunk.id not in identifiers:
            return ctx.text(f'файл {name} назван в тексте, но не приложен — положи его в attachments',
                            f'the file {name} is named in the text but not attached — put it into attachments')
    return True


def _prose_ru(params):
    return 'текст не называет вложений, которых нет в attachments'


def _prose_en(params):
    return 'the text names no attachment missing from attachments'


ASSERTIONS = (
    ('recognizer.text_names_attached', text_names_attached, (), True,
     'Текст не называет вложений, которых нет среди приложенных: имя вложения ленты или родословной в тексте — только '
     'вместе с ним в attachments.',
     {'ru': _prose_ru, 'en': _prose_en}),
)
