# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Словарь и регистрация (ТЗ ЧАСТЬ 4).

§4.1: регистрация происходит ВНУТРИ рабочего процесса, снаружи передаётся не
класс, а путь, по которому его взять. Класс через границу процесса не
переносим, и попытка передавать его кончилась бы тем, что библиотека
загружалась бы дважды.

Движок при этом остаётся без знаний о командах (§0.2): здесь есть словарь
"имя -> класс" и ничего про то, что эти классы делают. Проверочный вопрос -
работает ли всё при нуле команд - выполняется: пустой реестр законен.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from .commands import builtin_module_for
from .declaration import Declaration, DeclarationError, declaration_of
from .host_door import get_host
from .lexer import LexError, Pos
from .messages import MessageId

# ⚠ Ни динамического импорта, ни файловой системы здесь нет: реестр живёт и на
# стороне хозяина, а там то и другое - только через дверь хоста. Встроенные
# команды берутся статическим относительным импортом (`commands.
# builtin_module_for`), файл команды по пути грузит дверь
# (`load_command_file`). Тест-сторож следит за этим по дереву разбора.


class RegistrationError(Exception):
    """Ошибка регистрации. Для того, кто разворачивает, не для модели.

    См. РЕШЕНИЕ 5 в declaration.py: эти тексты в каталог §9.1 не кладутся,
    потому что каталог существует ради проверки "безопасно при прямой пересылке
    модели", а регистрация происходит там, где никакой модели ещё нет.
    """


class LookupError_(LexError):
    """Отказ поиска имени (§4.3). Тексты - в каталоге, они уходят модели."""


@dataclass(frozen=True)
class CommandEntry:
    name: str
    declaration: Declaration


@dataclass
class Registry:
    """Словарь команд одного поколения (§4.5).

    Поколение принадлежит составу, а не процессу: каждый рабочий процесс
    помнит, с каким поднят, и после смены состава новые прогоны уходят в
    процессы текущего поколения, а прежние доживают своё.
    """

    generation: int = 0
    _entries: dict[str, CommandEntry] = field(default_factory=dict)
    #: Загрузка файла команды по пути: `loader(path) -> модуль`. Не задана -
    #: берётся у текущей двери хоста (`get_host().load_command_file`) в момент
    #: регистрации. Хост передаёт метод СВОЕЙ двери.
    loader: Callable[[str], Any] | None = None

    # -- регистрация -------------------------------------------------------

    def register(self, cls: type) -> Declaration:
        declaration = declaration_of(cls)
        if declaration is None:
            raise RegistrationError(
                f"класс {cls.__name__} не помечен как команда: нет @command"
            )
        name = declaration.name
        if name in self._entries:
            # §4.4: конфликт имён - отказ регистрации, а не "последний победил".
            # Молчаливая победа последнего означала бы, что состав зависит от
            # порядка загрузки файлов.
            existing = self._entries[name].declaration
            raise RegistrationError(
                f"имя команды {name!r} занято: уже зарегистрирован "
                f"{existing.cls.__name__ if existing.cls else '?'}"
            )
        self._entries[name] = CommandEntry(name, declaration)
        return declaration

    def register_path(self, path: Any) -> list[Declaration]:
        """Загрузить файл и зарегистрировать найденные в нём команды.

        §4.1, требования к автору: загрузка файла ничего не делает, кроме
        объявления. Файл загружается в КАЖДОМ процессе пула, и работа при
        загрузке повторится столько раз, сколько процессов.

        Встроенный файл (каталог `commands/` самого пакета) берётся статическим
        относительным импортом - под тем именем, под которым пакет загружен в
        ЭТОМ процессе. Любой другой грузит дверь хоста.
        """
        file = str(path)
        module = builtin_module_for(file)
        if module is None:
            loader = self.loader or get_host().load_command_file
            try:
                module = loader(file)
            except DeclarationError:
                raise
            except FileNotFoundError:
                raise RegistrationError(f"файл команды не найден: {file}")
            except Exception as err:  # noqa: BLE001 - причина уходит целиком
                raise RegistrationError(
                    f"файл команды не загрузился: {file}: {err}"
                )

        found: list[Declaration] = []
        for attr in vars(module).values():
            if isinstance(attr, type) and declaration_of(attr) is not None:
                if getattr(attr, "__module__", None) != module.__name__:
                    continue  # импортированное из другого файла - не наше
                found.append(self.register(attr))
        if not found:
            raise RegistrationError(f"в файле нет ни одной команды: {file}")
        return found

    # -- поиск -------------------------------------------------------------

    def has(self, name: str) -> bool:
        return name in self._entries

    def lookup(
        self,
        name: str,
        allowed: frozenset[str] | set[str],
        pos: Pos | None = None,
    ) -> Declaration:
        """Найти команду с двумя разными отказами (§4.3).

        Порядок проверок важен: сначала существование, потом разрешение.
        Обратный порядок дал бы "запрещена" на опечатку, и агент правил бы
        подход там, где надо править имя.

        Оба отказа перечисляют доступное. Отсылать к `help` нельзя: своих
        команд движок не заводит (§4.6), и такой команды может не быть - тогда
        отказ вёл бы в никуда, а модель получила бы второй такой же.
        """
        where = pos or Pos(1, 1)
        # ⚠ Пересечение, а не просто разрешённое. Иначе отказ «нет команды
        # `cat`» перечислял бы `cat` среди доступных - совет невыполним, и это
        # провал проверки §9.4 в самом частом отказе движка.
        usable = sorted(name for name in allowed if name in self._entries)
        listing = ", ".join(usable) if usable else "none"
        entry = self._entries.get(name)
        if entry is None:
            raise LookupError_(
                MessageId.COMMAND_NOT_AVAILABLE, where, name=name, allowed=listing
            )
        if name not in allowed:
            raise LookupError_(
                MessageId.COMMAND_NOT_ALLOWED, where, name=name, allowed=listing
            )
        return entry.declaration

    # -- перечни -----------------------------------------------------------

    def listing(self) -> list[dict]:
        """Всё зарегистрированное - тому, кто разворачивает (§4.6).

        ⚠ Это данные, а не команда: движок своих команд не заводит (§0.2).
        Захочет вызывающий дать агенту `help` - регистрирует её сам, и она
        берёт данные отсюда.
        """
        return [
            {
                "name": entry.name,
                "description": entry.declaration.description,
                # ⚠ Отличия отдаются ВСЕГДА, даже пустые.
                #
                # Пустой перечень - не пробел, а сведение: работает как ждёшь.
                # Отсутствие ключа вызывающему пришлось бы толковать самому, и
                # он не отличил бы «отличий нет» от «забыли положить».
                "differences": list(entry.declaration.differences),
                "flags": [
                    {
                        "forms": list(flag.forms),
                        "takes_value": flag.takes_value,
                        "description": flag.description,
                    }
                    for flag in entry.declaration.flags
                ],
                # ⚠ Видов больше нет: по конвейеру течут байты. Осталась
                # необязательная подсказка типа, которую движок не толкует.
                "hint": entry.declaration.hint,
            }
            for entry in sorted(self._entries.values(), key=lambda e: e.name)
        ]

    def documentation(
        self,
        only: list[str] | set[str] | None = None,
        exclude: list[str] | set[str] | None = None,
    ) -> dict:
        """Сведения о командах - вызывающему, без всякого исполнения.

        ⚠ ОТДАЁТСЯ СТРУКТУРА, А НЕ ТЕКСТ.

        Текст собирает вызывающий: он знает, какие команды разрешены этому
        агенту, в каком порядке их показать и сколько места отвести. Отдай мы
        готовый абзац - ему пришлось бы его разбирать.

        Отборы:

            only       указан - отдаются только названные
            exclude    вычитается из того, что осталось

        ⚠ Имя, которого нет, - НЕ ОТКАЗ, а пропуск. Но пропущенные
        возвращаются списком: иначе вызывающий не узнает об опечатке и будет
        думать, что команды просто нет.
        """
        известные = {entry.name for entry in self._entries.values()}
        пропущено: list[str] = []

        отобранные = известные
        if only is not None:
            запрошено = list(only)
            пропущено.extend(имя for имя in запрошено if имя not in известные)
            отобранные = {имя for имя in запрошено if имя in известные}

        if exclude is not None:
            для_вычитания = list(exclude)
            пропущено.extend(
                имя for имя in для_вычитания if имя not in известные
            )
            отобранные = отобранные - set(для_вычитания)

        сведения = {
            запись["name"]: {
                "description": запись["description"],
                "differences": запись["differences"],
                "flags": запись["flags"],
            }
            for запись in self.listing()
            if запись["name"] in отобранные
        }
        return {"commands": сведения, "missing": пропущено}

    def help_listing(self, allowed: frozenset[str] | set[str]) -> list[dict]:
        """Справка агенту: только разрешённое в этом прогоне (§9.6).

        Разница с listing() намеренная: полный состав нужен тому, кто
        разворачивает; агенту незачем видеть то, чем он не может
        воспользоваться.
        """
        return [item for item in self.listing() if item["name"] in allowed]

    def names(self) -> list[str]:
        return sorted(self._entries)

    def __len__(self) -> int:
        return len(self._entries)


@dataclass
class Composition:
    """Состав с поколением (§4.5).

    Смена состава увеличивает поколение. Прогоны, начатые при прежнем, доживают
    в своих процессах; новые уходят в процессы текущего.

    ⚠ Разрыв возможен и объясним: перечень §4.6 отвечает по ТЕКУЩЕМУ поколению,
    а доживающий прогон работает по прежнему. Кому разрыв мешает - дожидается,
    пока прежние процессы освободятся.
    """

    _paths: tuple[str, ...] = ()
    generation: int = 0

    def set_paths(self, paths: list[str] | tuple[str, ...]) -> int:
        new = tuple(paths)
        if new != self._paths:
            self._paths = new
            self.generation += 1
        return self.generation

    @property
    def paths(self) -> tuple[str, ...]:
        return self._paths

    def build(self) -> Registry:
        """Собрать словарь. Зовётся при подъёме рабочего процесса."""
        registry = Registry(generation=self.generation)
        for path in self._paths:
            registry.register_path(path)
        return registry
