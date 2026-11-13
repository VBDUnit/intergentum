# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Память детекторов одного агента (`LoopState` канона, П4): что уже просмотрено в потоке генерации и кольца ленты.

Меняют её только синхронные обработчики событий лент — под замком ядра, по одному, поэтому замков у неё нет и быть не
должно; `deque` с пределом — кольцо фиксированного размера (вне этажей слоя примитивов: писатель один). Создаётся
лениво при первом событии агента (влитые из снимка агенты подхватываются сами, кольца греются с нуля — задокументированная
слепота на глубину колец, арх §4)."""
import collections
import hashlib

#: Сколько id законченных сообщений помнить, чтобы не учесть одно сообщение дважды (правка меты, заполнение слота и
#: замена содержимого приходят разными событиями об одном сообщении).
DONE_MEMORY = 64


class FieldWindow:
    """Поле генерации (`content`, `thinking`) текущего ответа: сколько символов уже просмотрено; сколько набралось с
    последнего дорогого такта — у каждого дорогого детектора своё; записные книжки детекторов; `alert` — неточный
    детектор что-то заподозрил: дорогой поиск точного повтора идёт чаще (П1: подозрение учащает проверку)."""
    __slots__ = ('seen', 'since', 'notes', 'alert')

    def __init__(self):
        self.seen = 0
        self.since = {}
        self.notes = {}
        self.alert = False


class Memory:
    __slots__ = ('message_id', 'fields', 'feed', 'tools', 'done', 'order', 'last_own_text', 'notes')

    def __init__(self, feed_size):
        self.message_id = None               # ответ, чей поток сейчас смотрим
        self.fields = {}                     # поле → FieldWindow
        self.feed = collections.deque(maxlen=feed_size)    # (своё ли, отпечаток, id сообщения)
        self.tools = collections.deque(maxlen=feed_size)   # (отпечаток тройки «тул, аргументы, результат», id ответа)
        self.done = set()
        self.order = collections.deque()
        self.last_own_text = None            # текст последнего своего законченного сообщения (для D8)
        self.notes = {}                      # записные книжки ленточных детекторов

    def window(self, message_id, field):
        """Окно поля потока; новый ответ — окна с нуля."""
        if message_id != self.message_id:
            self.message_id = message_id
            self.fields = {}
        window = self.fields.get(field)
        if window is None:
            window = self.fields[field] = FieldWindow()
        return window

    def finish(self, message_id):
        """Отметить сообщение учтённым → `False`, если оно уже было учтено."""
        if message_id in self.done:
            return False
        self.done.add(message_id)
        self.order.append(message_id)
        while len(self.order) > DONE_MEMORY:
            self.done.discard(self.order.popleft())
        return True


def normalized(text):
    """Текст для сравнения сообщений: регистр и пробельные промежутки не различаются (TODO §18 канона)."""
    return ' '.join(text.casefold().split())


def fingerprint(text):
    """Отпечаток для сравнения на равенство (не хранилище и не сериализация: живёт только в памяти надзора)."""
    return hashlib.blake2b(text.encode('utf-8'), digest_size=16).hexdigest()


def canonical(value):
    """Каноническая строка значения аргумента для сравнения вызовов: словари — по ключам, порядок полей не важен."""
    if isinstance(value, dict):
        return '{' + ','.join(f'{canonical(key)}:{canonical(value[key])}' for key in sorted(value, key=str)) + '}'
    if isinstance(value, (list, tuple)):
        return '[' + ','.join(canonical(item) for item in value) + ']'
    return repr(value)
