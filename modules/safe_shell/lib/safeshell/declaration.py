# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Объявление команды (ТЗ §3.2-§3.8, §4.2).

Команда - класс с двумя сторонами (§3.1). Здесь только форма объявления:
декораторы и то, что даётся при регистрации. Реестр - в registry.py.

ГЛАВНАЯ ЛОВУШКА КОНСТРУКЦИИ, §3.6. Класс один, а экземпляра ДВА: один живёт
в рабочем процессе, другой у вызывающего. Общего `self` между ними НЕ
СУЩЕСТВУЕТ. Написанное так:

    @main
    async def run(self, ctx, path):
        self.path = path                  # положил в СВОЙ экземпляр
        await ctx.call("open_it")         # позвал ту сторону

    @host
    async def open_it(self, access, data):
        return await access.open(self.path)   # у ДРУГОГО экземпляра его нет

не сломается громко: атрибут установлен, класс тот же, а значения не будет.
Всё, что нужно той стороне, идёт АРГУМЕНТАМИ ВЫЗОВА.

⚠ РЕШЕНИЕ 5. Ошибки регистрации в каталог сообщений (§9.1) НЕ кладутся.
Каталог существует ради проверки §0.3 - "любой текст безопасен при прямой
пересылке модели". Регистрация происходит при развёртывании, когда никакой
модели ещё нет, а её ошибки адресованы человеку, который пишет команды:
"класс без главного метода" ему полезно, а модели - вредно и бессмысленно.
Смешав их в одном каталоге, мы бы либо испортили тексты для человека, либо
протащили в каталог строки, которые проверку §0.3 не проходят и не должны.
Поэтому это отдельный класс исключений, наружу к модели не уходящий.
"""

from __future__ import annotations

import inspect as _inspect
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable

# Разметка, по которой реестр находит части класса (§4.1: "находимый по
# разметке"). Атрибуты, а не имена методов: имя метода - дело автора.
_MAIN_MARK = "__safeshell_main__"
_HOST_MARK = "__safeshell_host__"
_TEARDOWN_MAIN_MARK = "__safeshell_teardown_main__"
_TEARDOWN_HOST_MARK = "__safeshell_teardown_host__"
_DECLARATION = "__safeshell_declaration__"


class DeclarationError(Exception):
    """Ошибка объявления команды. Для того, кто пишет команды, не для модели."""


# --- виды значений (§6.2) -------------------------------------------------

#: Подсказка типа на выходе - необязательная, движком не толкуемая.
#:
#: ⚠ Прежде здесь был закрытый перечень ВИДОВ значений, и движок сверял
#: соседей по конвейеру. Отменено: сверка была протечкой знания о содержании
#: данных в слой, который о содержании знать не должен (ТЗ байтового потока,
#: §0.2). Двоичное через неё не проходило вовсе.

# 125 занят движком под "любое другое исключение" (§6.4). Объявить его
# кодом-результатом нельзя - иначе различение сбоя и результата размоется.
RESERVED_FAILURE_CODE = 125
RESERVED_NOT_FOUND_CODE = 127


class TeardownReason(str, Enum):
    """Причина, с которой зовётся завершение (§3.8).

    Кому всё равно - не смотрит. Кому не всё равно - ветвится: "ответить
    некому, значит откатываю, а не досылаю".
    """

    FINISHED = "finished"
    CANCELLED = "cancelled"
    WORKER_DIED = "worker_died"


# --- флаги (§4.2, ЧАСТЬ 8) ------------------------------------------------


@dataclass(frozen=True)
class Flag:
    """Объявление одного флага.

    Имя параметра обязательно и задаётся отдельно: имена флагов не всегда
    годятся как имена параметров (§4.2). `--ignore-case` параметром быть не
    может, а `--2` не может тем более.
    """

    forms: tuple[str, ...]
    param: str
    takes_value: bool = False
    description: str = ""
    #: Можно ли писать флаг несколько раз, собирая значения в список.
    #:
    #: ⚠ Нужно там, где настоящая утилита это допускает: `grep -e один -e два`
    #: - обычная запись. Без этого движок отказывал на повторе, и отказ был
    #: верен по своему правилу, но неверен по существу.
    repeatable: bool = False

    def __init__(
        self,
        *forms: str,
        param: str,
        takes_value: bool = False,
        description: str = "",
        repeatable: bool = False,
    ) -> None:
        if not forms:
            raise DeclarationError("флаг объявлен без единой формы записи")
        for form in forms:
            if not form.startswith("-") or form in ("-", "--"):
                raise DeclarationError(
                    f"форма флага {form!r} должна начинаться с - или --"
                )
            if "=" in form or any(c.isspace() for c in form):
                raise DeclarationError(f"форма флага {form!r} содержит = или пробел")
        if not param.isidentifier():
            raise DeclarationError(f"имя параметра {param!r} не годится как имя")
        object.__setattr__(self, "forms", tuple(forms))
        object.__setattr__(self, "param", param)
        object.__setattr__(self, "takes_value", takes_value)
        object.__setattr__(self, "description", description)
        object.__setattr__(self, "repeatable", repeatable)

    @property
    def display(self) -> str:
        return ", ".join(self.forms)


# --- объявление команды ---------------------------------------------------


@dataclass
class Declaration:
    """Что известно о команде до всякого вызова (§4.2)."""

    name: str
    description: str
    #: Чем команда отличается от того, что модель уже знает.
    #:
    #: ⚠ ЭТО НЕ ОПИСАНИЕ КОМАНДЫ. Модель знает `grep` лучше нас - он в её
    #: весах, она писала его тысячи раз. Описать его целиком значит потратить
    #: контекст на известное и заодно создать повод сомневаться: раз описали,
    #: наверное, чем-то отличается.
    #:
    #: Здесь отвечают на один вопрос: ЧЕМ ЭТО ОТЛИЧАЕТСЯ ОТ ПРИВЫЧНОГО.
    #: Пустой перечень - законное значение и полезное сведение: работает как
    #: ждёшь.
    #:
    #: ⚠ Правила написания - в `ОТЛИЧИЯ.md` рядом с этим файлом. Коротко:
    #:
    #:   писать ЧТО, никогда ЧЕМУ - причина это сведения об устройстве,
    #:   модели они не нужны и вредны;
    #:
    #:   никогда не сообщать о НЕПОЛНОТЕ: «запрещён», а не «не поддерживается».
    #:   Полная утилита с недостающим флагом - вещь неестественная, и модель
    #:   спросит себя, почему его нет. Первый же ответ будет верным;
    #:
    #:   никогда не сообщать, что команда или оболочка не настоящие.
    differences: tuple[str, ...] = ()
    flags: tuple[Flag, ...] = ()
    result_codes: frozenset[int] = frozenset({0})
    negative_codes: frozenset[int] = frozenset()
    #: Подсказка типа на выходе. `None` - команда о типе ничего не говорит,
    #: и подсказка предыдущего звена едет дальше как есть.
    #:
    #: ⚠ Объявлять «я работаю с байтами» не нужно: с байтами работают все,
    #: это не свойство команды.
    hint: str | None = None
    #: Подсказка, зависящая от флага: `{"-n": "text/plain"}`.
    hint_when: dict[str, str] = field(default_factory=dict)
    #: Имя параметра, в который уходит сокращённая запись числа: `-3` вместо
    #: `-n 3`. Объявляет КОМАНДА, движок знает только форму - иначе он начал
    #: бы знать, что у `head` есть счёт строк (§0.2).
    numeric_shorthand: str | None = None


    #: Сколько позиционных аргументов принимает главный метод. None означает
    #: «сколько угодно» - у метода есть *args.
    max_positional: int | None = 0
    main: Callable[..., Any] | None = None
    host_methods: dict[str, Callable[..., Any]] = field(default_factory=dict)
    teardown_main: Callable[..., Any] | None = None
    teardown_host: Callable[..., Any] | None = None
    cls: type | None = None

    def flag_by_form(self, form: str) -> Flag | None:
        for flag in self.flags:
            if form in flag.forms:
                return flag
        return None

    def supported_forms(self) -> list[str]:
        return [form for flag in self.flags for form in flag.forms]

    def hint_for(self, given_forms: set[str]) -> tuple[str | None, bool]:
        """Подсказка при данных флагах и признак «команда о типе сказала».

        ⚠ Два значения, а не одно: «ничего не сказала» и «сказала, что не
        знает» - разные вещи. В первом случае прежняя подсказка едет дальше,
        во втором снимается.
        """
        for form, hint in self.hint_when.items():
            if form in given_forms:
                return hint, True
        if self.hint is not None:
            return self.hint, True
        return None, False


# --- декораторы -----------------------------------------------------------


def main(method: Callable[..., Any]) -> Callable[..., Any]:
    """Главный метод: один, обязательный, живёт в рабочем процессе (§3.2)."""
    setattr(method, _MAIN_MARK, True)
    return method


def host(name_or_method: str | Callable[..., Any], *, system: bool = False):
    """Метод на стороне вызывающего (§3.3).

    Зовётся ПО ИМЕНИ (§3.4), а не мешком байт: разбор делает движок, а автор
    просто пишет несколько методов. Имя по умолчанию - имя метода.
    system=True передаёт SystemContext вместо одного файлового интерфейса.
    """

    def apply(method: Callable[..., Any], name: str) -> Callable[..., Any]:
        if not _inspect.iscoroutinefunction(method):
            # §3.3: обращения наружу у вызывающего асинхронные, и метод обязан
            # быть таким же. Ловим здесь, а не при первом обмене на проде.
            raise DeclarationError(
                f"метод стороны вызывающего {name!r} должен быть асинхронным"
            )
        setattr(method, "needs_system_context", system)
        setattr(method, _HOST_MARK, name)
        return method

    if callable(name_or_method):
        return apply(name_or_method, name_or_method.__name__)

    chosen = name_or_method

    def decorator(method: Callable[..., Any]) -> Callable[..., Any]:
        return apply(method, chosen)

    return decorator


def teardown_main(method: Callable[..., Any]) -> Callable[..., Any]:
    """Завершение стороны рабочего процесса (§3.8). Кто открыл, тот закрывает."""
    setattr(method, _TEARDOWN_MAIN_MARK, True)
    return method


def teardown_host(method=None, *, system: bool = False):
    """Завершение стороны вызывающего (§3.8).

    Именно эту сторону зовёт хостовая часть библиотеки, когда рабочий процесс
    умер: движка в тот момент нет, и "движок зовёт всегда" превратилось бы в
    "всегда, кроме самого важного случая".
    """
    def decorate(fn):
        setattr(fn, _TEARDOWN_HOST_MARK, True)
        setattr(fn, "needs_system_context", system)
        return fn

    return decorate(method) if method is not None else decorate


def command(
    name: str,
    *,
    description: str = "",
    differences: tuple[str, ...] | list[str] | str = (),
    flags: tuple[Flag, ...] | list[Flag] = (),
    result_codes: tuple[int, ...] | list[int] = (0,),
    negative_codes: tuple[int, ...] | list[int] = (),
    hint: str | None = None,
    hint_when: dict[str, str] | None = None,
    numeric_shorthand: str | None = None,
):
    """Объявить класс командой.

    ⚠ Имя - только параметром, не от имени класса (§4.2). Имя команды это часть
    договора с моделью: оно попадает в описание инструмента, в перечень
    разрешённых, в тексты отказов. Имя класса - деталь реализации, и связав их,
    мы получили бы смену договора при переименовании класса.

    ⚠ `differences` - ОТЛИЧИЯ, а не описание. Модель знает привычные команды
    лучше нас; здесь пишут только то, чем наша от привычной отличается.
    Правила - в `ОТЛИЧИЯ.md`; коротко: писать ЧТО, никогда ЧЕМУ; «запрещён»,
    а не «не поддерживается»; никогда не сообщать, что команда не настоящая.
    """

    def decorator(cls: type) -> type:
        declaration = _build(
            cls,
            name=name,
            description=description,
            differences=_как_перечень(differences),
            flags=tuple(flags),
            result_codes=tuple(result_codes),
            negative_codes=tuple(negative_codes),
            hint=hint,
            hint_when=dict(hint_when or {}),
            numeric_shorthand=numeric_shorthand,
        )
        setattr(cls, _DECLARATION, declaration)
        return cls

    return decorator


def _как_перечень(differences) -> tuple[str, ...]:
    """Привести отличия к перечню строк.

    ⚠ Отличий бывает несколько, и это ПЕРЕЧЕНЬ, а не фраза: вызывающий склеит
    их в общий текст, и абзацы прозы там мешают. Одна строка тоже принимается -
    для удобства автора, у которого отличие ровно одно.
    """
    if isinstance(differences, str):
        строки = [строка.strip() for строка in differences.splitlines()]
        return tuple(строка for строка in строки if строка)
    return tuple(str(строка).strip() for строка in differences if str(строка).strip())


def _build(
    cls: type,
    *,
    name: str,
    description: str,
    differences: tuple[str, ...] = (),
    flags: tuple[Flag, ...],
    result_codes: tuple[int, ...],
    negative_codes: tuple[int, ...],
    hint: str | None,
    hint_when: dict[str, str],
    numeric_shorthand: str | None = None,
) -> Declaration:
    if not name or any(c.isspace() for c in name):
        raise DeclarationError(f"имя команды {name!r} пусто или содержит пробел")
    if numeric_shorthand is not None and not numeric_shorthand.isidentifier():
        raise DeclarationError(
            f"имя параметра сокращения {numeric_shorthand!r} не годится как имя"
        )

    _check_flags(flags)
    _check_codes(result_codes)
    _check_codes(negative_codes)
    if 0 in negative_codes or not set(negative_codes).issubset(result_codes):
        raise DeclarationError("negative_codes must be nonzero members of result_codes")

    found_main: Callable[..., Any] | None = None
    hosts: dict[str, Callable[..., Any]] = {}
    td_main: Callable[..., Any] | None = None
    td_host: Callable[..., Any] | None = None

    for attr in dir(cls):
        member = getattr(cls, attr, None)
        if not callable(member):
            continue
        if getattr(member, _MAIN_MARK, False):
            if found_main is not None:
                raise DeclarationError(
                    f"команда {name!r}: два главных метода, а должен быть один"
                )
            found_main = member
        host_name = getattr(member, _HOST_MARK, None)
        if host_name is not None:
            if host_name in hosts:
                raise DeclarationError(
                    f"команда {name!r}: два метода стороны вызывающего "
                    f"с именем {host_name!r}"
                )
            hosts[host_name] = member
        if getattr(member, _TEARDOWN_MAIN_MARK, False):
            if td_main is not None:
                raise DeclarationError(
                    f"команда {name!r}: два завершения стороны рабочего процесса"
                )
            td_main = member
        if getattr(member, _TEARDOWN_HOST_MARK, False):
            if td_host is not None:
                raise DeclarationError(
                    f"команда {name!r}: два завершения стороны вызывающего"
                )
            td_host = member

    if found_main is None:
        raise DeclarationError(
            f"команда {name!r}: нет главного метода, помеченного @main"
        )

    return Declaration(
        max_positional=_count_positional(found_main),
        name=name,
        description=description,
        differences=differences,
        flags=flags,
        result_codes=frozenset(result_codes),
        negative_codes=frozenset(negative_codes),
        hint=hint,
        hint_when=hint_when,
        numeric_shorthand=numeric_shorthand,
        main=found_main,
        host_methods=hosts,
        teardown_main=td_main,
        teardown_host=td_host,
        cls=cls,
    )


def _count_positional(method: Callable[..., Any]) -> int | None:
    """Сколько позиционных берёт главный метод, не считая себя и контекст.

    Нужно, чтобы лишний аргумент давал ВНЯТНЫЙ отказ, а не падение внутри
    вызова с голым кодом 125. Разница видна на `uniq файл`: настоящая uniq
    файлы принимает, и «команда не смогла отработать» отправило бы автора
    искать ошибку не там.
    """
    signature = _inspect.signature(method)
    names: list[str] = []
    for parameter in signature.parameters.values():
        if parameter.kind is _inspect.Parameter.VAR_POSITIONAL:
            return None
        if parameter.kind in (
            _inspect.Parameter.POSITIONAL_ONLY,
            _inspect.Parameter.POSITIONAL_OR_KEYWORD,
        ):
            names.append(parameter.name)
    # ⚠ Метод берётся ИЗ КЛАССА, а не из экземпляра, поэтому `self` в
    # сигнатуре есть - вычитаются оба служебных параметра, свой и контекст.
    служебных = 1 if names and names[0] in ("self", "cls") else 0
    служебных += 1  # контекст
    return max(0, len(names) - служебных)


def _check_flags(flags: tuple[Flag, ...]) -> None:
    seen_forms: set[str] = set()
    seen_params: set[str] = set()
    for flag in flags:
        for form in flag.forms:
            if form in seen_forms:
                raise DeclarationError(f"форма флага {form!r} объявлена дважды")
            seen_forms.add(form)
        if flag.param in seen_params:
            raise DeclarationError(f"имя параметра {flag.param!r} занято другим флагом")
        seen_params.add(flag.param)


def _check_codes(codes: tuple[int, ...]) -> None:
    for code in codes:
        if not isinstance(code, int) or isinstance(code, bool):
            raise DeclarationError(f"код-результат {code!r} не целое число")
        if code < 0 or code > 255:
            raise DeclarationError(f"код-результат {code} вне диапазона 0..255")
        if code == RESERVED_FAILURE_CODE:
            # §6.4: 125 занят движком, и объявить его результатом нельзя.
            raise DeclarationError(
                f"код {RESERVED_FAILURE_CODE} нельзя объявить кодом-результатом: "
                "он означает сбой"
            )
        if code == RESERVED_NOT_FOUND_CODE:
            raise DeclarationError(
                f"код {RESERVED_NOT_FOUND_CODE} нельзя объявить кодом-результатом: "
                "он означает отсутствующее имя"
            )



def declaration_of(cls: type) -> Declaration | None:
    return getattr(cls, _DECLARATION, None)
