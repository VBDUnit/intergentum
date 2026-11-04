# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Утверждение над текстом и его вложениями (арх модуля §11, канон v26.177; ТЗ «finish_task возвращает вложения» §1а):
`recognizer.text_names_attached` — в тексте нет видимых имён вложений, которых нет среди приложенных.

Корень — словарь `{value: текст, attachments: чанки}` (в праве — `uses: [attachments]`); аргумент `attachments` не
передан — ключа нет, это пустой набор. Слова, похожие на имя вложения (без пробелов и слешей, с точкой и расширением;
по краям отрезаются кавычки и знаки препинания), ищутся тем же поиском по видимому имени, что у аргументов-вложений
(`launch.attachments.find_by_name`: лента вызывающего и его родословная в пределах комнаты). Не нашлось — не вложение,
не помеха; нашлось и не приложено — провал с причиной, что делать. Синхронное: на слово — один атомарный восходящий
поиск ядра, ленту целиком не перебирает."""
from kernel.entities.chunks import Chunk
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
    for word in text.split():
        word = word.strip(_EDGES)
        if _name_like(word) and word not in out:
            out.append(word)
    return out


def _name_like(word):
    """Без слешей, с точкой и расширением из латинских букв и цифр, с непустым началом."""
    if '/' in word or '\\' in word:
        return False
    stem, dot, extension = word.rpartition('.')
    return bool(dot and stem and extension) and all(letter in _EXTENSION for letter in extension)


def _attached(value):
    """Видимые имена приложенного: один чанк, кортеж чанков или ничего."""
    if isinstance(value, Chunk):
        value = (value,)
    if not isinstance(value, tuple):
        return set()
    return {chunk.visible_name for chunk in value if isinstance(chunk, Chunk)}


def text_names_attached(argument, ctx):
    if not isinstance(argument, dict) or not isinstance(argument.get(VALUE), str):
        return ctx.text('корень — не словарь с текстом value (в праве нужно uses: [attachments])',
                        'the root is not a dictionary with the text value (the right needs uses: [attachments])')
    if ctx.caller is None:
        return ctx.text('нет вызывающего: вложения искать не у кого',
                        'there is no caller: there is no one to look for attachments at')
    attached = _attached(argument.get(ATTACHMENTS))
    for name in _names_in(argument[VALUE]):
        if name in attached:
            continue
        chunk = named.find_by_name(state.CTX, ctx.caller, name)
        if chunk is not None and chunk.visible_name not in attached:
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
