# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Эталонная модель комбинаторного стенда цепочек: что обязано выйти из цепочки по правилам канона, посчитанное
наивно, списками. Значение элемента: текст (один чанк), список текстов (набор чанков), словарь (структура).

Мощность — ось, независимая от типа (вердикт архитектора 1.11г): звено «элемент → …» после потока применяется к
каждому элементу; звено, принимающее поток, видит весь поток; цепочка отдаёт поток, если поток на выходе последнего
звена. Позиции: генератор — первым или после анализатора; после анализатора — генератор или конец."""
import collections

CHUNKS = 'chunks'
ANALYZER = 'analyzer'
GENERATOR = 'generator'
II, IS, SI, SS = 'ii', 'is', 'si', 'ss'
CARDS = (II, IS, SI, SS)

Link = collections.namedtuple('Link', 'role card tag count multi')


def text_of(value):
    if isinstance(value, dict):
        return '{' + str(value['value']) + '}'
    if isinstance(value, list):
        return '[' + '+'.join(value) + ']'
    return value


def _result(link, text):
    if link.role == ANALYZER:
        return {'value': text}
    return [f'{text}#0', f'{text}#1'] if link.multi else text


def produce(link, value):
    """Звено, не принимающее поток, на один входной элемент: «→ элемент» — один результат (`count == 0` — ни одного:
    ось «звено без результата», ТЗ 1.15ж пакет 1.11), «→ поток» — count."""
    text = text_of(value)
    if link.card == II:
        return [] if link.count == 0 else [_result(link, f'{link.tag}({text})')]
    return [_result(link, f'{link.tag}{i}({text})') for i in range(link.count)]


def feed(link, state, value):
    """Звено, принимающее поток: элемент на вход; «→ элемент» копит, «→ поток» отдаёт по элементу сразу."""
    text = text_of(value)
    state.append(text)
    if link.card == SI:
        return []
    return [_result(link, f'{link.tag}~({text})')]


def finish(link, state):
    if link.card == SI:
        return [_result(link, f'{link.tag}<' + '|'.join(state) + '>')]
    return [_result(link, f'{link.tag}$end{len(state)}')]


def input_stream(link):
    return link.card in (SI, SS)


def output_stream(link):
    return link.card in (IS, SS)


def valid(links):
    """Сборка допустима по позициям звеньев."""
    for index, link in enumerate(links):
        previous = links[index - 1] if index else None
        if link.role == GENERATOR and previous is not None and previous.role != ANALYZER:
            return False
        if previous is not None and previous.role == ANALYZER and link.role != GENERATOR:
            return False
    return True


def chain_output_stream(links):
    stream = False
    for link in links:
        if input_stream(link):
            stream = output_stream(link)
        elif output_stream(link):
            stream = True
    return stream


class NotSingle(AssertionError):
    """Одиночная цепочка дала не ровно один результат (например, пустой поток перед звеном «элемент → элемент»)."""


class NoResult(AssertionError):
    """Звено «элемент → элемент» не дало результата на элемент: по канону (арх 043 §5а, `Select`) это ошибка
    исполнения с именем звена в любом режиме, а не пропуск элемента."""


def run(links, value):
    """Результат цепочки: список элементов (поток) или один элемент."""
    stream = [value]
    for link in links:
        if input_stream(link):
            state, out = [], []
            for item in stream:
                out.extend(feed(link, state, item))
            out.extend(finish(link, state))
            stream = out
        else:
            out = []
            for item in stream:
                produced = produce(link, item)
                if not produced and link.card == II:
                    raise NoResult(f'модель: звено {link.tag} без результата')
                out.extend(produced)
            stream = out
    if chain_output_stream(links):
        return stream
    if len(stream) != 1:
        raise NotSingle(f'модель: одиночная цепочка дала {len(stream)} элементов')
    return stream[0]
