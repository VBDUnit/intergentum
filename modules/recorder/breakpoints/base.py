# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Базовый класс условия точки останова (ТЗ `TZ_module_recorder` §6.2).

Условие знает: свой вид (`KIND`), как его собрать из параметров вкладки (`from_args` — вход из браузера проверяется
как вход тула), как его показать (`to_value`, `describe` на ru/en), на какие события ядра ему нужна подписка и в какой
форме (`events`), и как проверить повод (`check` — синхронно, микросекунды, без актов и ожиданий; `check_async` —
для асинхронной формы). Условия по времени (`timer = True`) проверяет секундный опрос (`check_time`).
Новый вид — наследник + строка реестра `kinds.KINDS`."""
from kernel.events import FORM_SYNC


class BreakpointArgsError(ValueError):
    """Параметры точки от вкладки негодны — понятный текст человеку."""


class Breakpoint:
    KIND = ''
    #: Название вида и его параметры — для формы вкладки (`breakpoint_kinds`).
    TITLE = {'ru': '', 'en': ''}
    PARAMS = ()
    timer = False

    def __init__(self, args):
        self.args = args

    @classmethod
    def from_args(cls, args):
        if args is None:
            args = {}
        if not isinstance(args, dict):
            raise BreakpointArgsError('параметры точки — словарь')
        unknown = set(args) - {name for name, _ in cls.PARAMS} - {'kind'}
        if unknown:
            raise BreakpointArgsError(f'у точки «{cls.KIND}» нет параметров {sorted(unknown)}')
        return cls(cls.parse(args))

    @classmethod
    def parse(cls, args):
        """Проверить и привести параметры → словарь значений 078 (то, что вернёт `to_value`)."""
        return {}

    def to_value(self):
        return dict(self.args)

    def describe(self):
        raise NotImplementedError

    def events(self):
        """Кортеж пар `(имя события ядра, форма)`; по умолчанию — ничего."""
        return ()

    def check(self, payload):
        return False

    async def check_async(self, payload):
        return False

    def check_time(self, now):
        return False

    def on_hit(self):
        """После срабатывания: вернуть `False`, чтобы точка выключилась (одноразовая)."""
        return True

    def forget(self, payload):
        """Повод очистить след (удалённое сообщение и т. п.) — по умолчанию ничего."""


SYNC = FORM_SYNC


def text_list(args, name, *, required=False):
    """Список непустых строк или `None` (не задан)."""
    value = args.get(name)
    if value is None or value == []:
        if required:
            raise BreakpointArgsError(f'{name} — обязательный непустой список')
        return None
    if not isinstance(value, list) or not value or not all(isinstance(item, str) and item for item in value):
        raise BreakpointArgsError(f'{name} — список непустых строк')
    return list(value)


def choice(args, name, allowed, default):
    value = args.get(name, default)
    if value not in allowed:
        raise BreakpointArgsError(f'{name} — одно из {list(allowed)}, получено {value!r}')
    return value


def flag(args, name, default):
    value = args.get(name, default)
    if not isinstance(value, bool):
        raise BreakpointArgsError(f'{name} — да/нет (bool)')
    return value


def joined(items):
    return ', '.join(items)
