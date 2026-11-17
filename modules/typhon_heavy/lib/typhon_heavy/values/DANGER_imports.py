# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

"""Оператор `import` (0.9.0): какие модули есть у прогона и что из них берётся.

`import` в языке НИЧЕГО НЕ ЗАГРУЖАЕТ. Модули — значения, уже существующие в прогоне:

    math, tre               всегда
    os, os.path             при файлах скрипта (`script_files`)
    модули фасадов          `python_modules` фасадов, ВЫДАННЫХ ЭТОМУ ПРОГОНУ

`import` лишь называет их: прозвище (`import math as m`), имя из модуля (`from math import
pi`), прозвище функции (`from math import sqrt` → `sqrt(2)` значит `math.sqrt(2)`).

# ─────────────── ⚠ НЕВЫДАННОЕ НЕОТЛИЧИМО ОТ НЕСУЩЕСТВУЮЩЕГО ───────────────

Фасад, не выданный этому прогону (загружен в воркер другим прогоном, зарегистрирован, но не
подключён здесь), отвечает на `import` ТЕМ ЖЕ текстом, тем же признаком и тем же перечнем, что
модуль, которого нет вовсе. В перечне — только выданное. Иначе `import` стал бы способом
узнать, какие библиотеки стоят у хозяина.

«Выдан» значит: его тип разрешён прогону И объект его точки входа создан хозяином на этот
прогон (`create`). Точка входа ищется по ИМЕНИ ТИПА, а не по имени в скрипте: хозяин вправе
создать объект под другим именем, а тип у объекта один.
"""

from ..errors import TyphonError, ErrorKind


# Подсказки для частых модулей, которых нет: модель пишет их по привычке.
_ПОДСКАЗКИ = {
    "re": "Use `tre` instead -- it is already available: `tre.search(p, s)`",
    "random": "There is no randomness here; your instructions show the sine hash",
}

_ИМЯ_В_ТЕКСТЕ = 64


def _имя(имя):
    if len(имя) > _ИМЯ_В_ТЕКСТЕ:
        return repr(имя[:_ИМЯ_В_ТЕКСТЕ]) + "..."
    return repr(имя)


def модули_фасадов(ev):
    """Модули фасадов, выданных прогону: имя модуля → значение.

    Значение — объект точки входа (`python_modules={"docx": "docx"}`) или пространство с
    точками (`{"PIL": ["Image", ...]}`). Точка входа, объекта которой хозяин не создал, в
    пространство не попадает; модуль из одной такой точки недоступен вовсе.

    ⚠ Два выданных прогону фасада, заявивших один модуль, — ошибка настройки хоста: неясно,
    чей `Image`. Ловится при сборке прогона (`проверить_модули_прогона`), сюда не доходит.
    """
    ev.serotonin.stress(1)
    from . import DANGER_files as _files
    tr = ev.type_registry
    разрешённые = getattr(ev.registry, "allowed_types", None)
    if tr is None or not разрешённые:
        return {}
    созданные = getattr(ev, "_созданные_объекты", None) or {}
    итог = {}
    for библиотека in tr.libraries():
        # ⚠ Плата — ТОЛЬКО за фасады, выданные прогону, и ПОСЛЕ проверки выдачи. Плати мы за
        # каждую библиотеку реестра, цена `import` выдавала бы, сколько фасадов загружено в
        # исполнитель другими прогонами (поймано тестом «невыданный неотличим»). Перебор
        # реестра ограничен конфигурацией хозяина, а не входом скрипта.
        модули = tr.python_modules_of(библиотека)
        if not модули:
            continue
        if not any(т in разрешённые for т in tr.types_of(библиотека)):
            continue
        ev.serotonin.stress(1)
        точки_фасада = tr.entries_of(библиотека)            # имя в скрипте → имя типа
        for модуль, точки in модули.items():
            ev.serotonin.stress(1)
            ev.serotonin.stress(len(модуль))
            if isinstance(точки, str):
                ev.serotonin.stress(len(точки))
                объект = созданные.get(точки_фасада.get(точки))
                if объект is not None:
                    итог[модуль] = объект
                continue
            выданные = {}
            ev.serotonin.stress(len(точки))
            for точка in точки:
                ev.serotonin.stress(1)
                ev.serotonin.stress(len(точка))
                объект = созданные.get(точки_фасада.get(точка))
                if объект is not None:
                    выданные[точка] = объект
            if выданные:
                итог[модуль] = _files.FacadeNamespace(модуль, выданные)
    return итог


def конфликт_модулей(type_registry, разрешённые):
    """Модуль, заявленный двумя фасадами, выданными одному прогону, — или None.

    Возвращает (модуль, фасад1, фасад2). Проверка при сборке прогона: отказ хосту до старта
    скрипта, а не на его `import`.
    """
    if type_registry is None or not разрешённые:
        return None
    чей = {}
    for библиотека in type_registry.libraries():
        if not any(т in разрешённые for т in type_registry.types_of(библиотека)):
            continue
        for модуль in type_registry.python_modules_of(библиотека):
            if модуль in чей:
                return модуль, чей[модуль], библиотека
            чей[модуль] = библиотека
    return None


def _перечень(serotonin, модули):
    serotonin.stress(1)
    serotonin.stress(len(модули))
    names = []
    for name in модули:
        serotonin.stress(1)
        serotonin.stress(len(name))
        if "." not in name:
            names.append(name)
    from .DANGER_methods import _merge_sort
    names = _merge_sort(serotonin, names)
    serotonin.stress(len(names))
    for name in names:
        serotonin.stress(len(name))
    return ", ".join(names)


def нет_модуля(ev, модули, полное, pos, *, relative=False):
    """Модуля нет у этого прогона — один ответ для несуществующего и невыданного."""
    ev.serotonin.stress(1)
    ev.serotonin.stress(len(полное))
    текст = "module %s is not available here; available: %s" % (_имя(полное), _перечень(ev.serotonin, модули))
    подсказка = _ПОДСКАЗКИ.get(полное)
    # ⚠ Отказ обязан давать ЗАМЕНУ, а не только диагноз (сторож `test_python_mismatch`
    # поймал первую версию без неё): модель, узнавшая «нет», без рецепта пробует следующий
    # модуль из памяти.
    текст += ". " + (подсказка if подсказка is not None else
                     "Use these, or write the code without the module")
    if relative:
        raise TyphonError(ErrorKind.PYTHON_MISMATCH, текст, pos, mismatch="import")
    raise TyphonError(ErrorKind.NAME, текст, pos, guest_type="ModuleNotFoundError")


def найти_модуль(ev, модули, полное, pos):
    ev.serotonin.stress(1)                                   # поиск модуля — единица (ТЗ 4.2)
    ev.serotonin.stress(len(полное))
    from .DANGER_member_names import check
    for component in полное.split("."):
        ev.serotonin.stress(1)
        check(component)
    значение = модули.get(полное)
    if значение is None:
        нет_модуля(ev, модули, полное, pos)
    return значение


def _члены(ev, модуль):
    """Имена, которые можно взять из модуля, — для отказа `import *`."""
    ev.serotonin.stress(1)
    from . import DANGER_math as _math
    from . import DANGER_regex as _re
    from . import DANGER_files as _files
    from . import DANGER_handles as _handles
    if _math.is_math_module(модуль):
        return sorted(set(_math._DISPATCH) | set(_math._CONSTS))
    if isinstance(модуль, _re.ReModule):
        return sorted(_re._RE_DISPATCH)
    if isinstance(модуль, _files.OsModule):
        return sorted(_files._ФУНКЦИИ_OS) + ["path"]
    if isinstance(модуль, _files.OsPathModule):
        return sorted(_files._ФУНКЦИИ_PATH)
    точки = _files.точки_пространства(ev.serotonin, модуль)
    if точки is not None:
        return точки
    if _handles.is_handle(модуль) and ev.type_registry is not None:
        return None
    return None


def отказ_звёздочке(ev, модуль, имя_модуля, pos):
    ev.serotonin.stress(1)
    ev.serotonin.stress(len(имя_модуля))
    члены = _члены(ev, модуль)
    if члены:
        ev.serotonin.stress(len(члены))
        for имя in члены:
            ev.serotonin.stress(1)
            ev.serotonin.stress(len(имя))
        перечень = "%s has: %s" % (_имя(имя_модуля), ", ".join(члены))
    else:
        перечень = "its members are listed in the description"
    raise TyphonError(
        ErrorKind.PYTHON_MISMATCH,
        "`from %s import *` is not available here: import names one by one. %s"
        % (имя_модуля if len(имя_модуля) <= _ИМЯ_В_ТЕКСТЕ else _имя(имя_модуля), перечень),
        pos, mismatch="import-star")


def _нет_имени(serotonin, имя, имя_модуля, pos, *, private=False):
    serotonin.stress(1)
    serotonin.stress(len(имя))
    serotonin.stress(len(имя_модуля))
    message = "cannot import name %s from %s" % (_имя(имя), _имя(имя_модуля))
    if private:
        return TyphonError(ErrorKind.PYTHON_MISMATCH, message, pos, mismatch="import")
    return TyphonError(ErrorKind.NAME, message, pos, guest_type="ImportError")


def член_модуля(ev, модуль, имя_модуля, имя, pos):
    """Что значит `from модуль import имя`: ("функция", None) — прозвище функции, или
    ("значение", значение) — имя получает значение.

    Путь тот же, что у точки в выражении (`math.pi`, `math.sqrt(...)`): белые списки модулей
    и реестр типов фасада. Отдельного перечня импортируемого нет — расходиться не с чем.
    """
    from . import DANGER_methods as _methods
    from . import DANGER_handles as _handles
    from . import DANGER_calls as _calls
    serotonin = ev.serotonin
    serotonin.stress(1)
    serotonin.stress(len(имя))
    from .DANGER_member_names import is_public
    if not is_public(имя):
        raise _нет_имени(serotonin, имя, имя_модуля, pos, private=True)
    from . import DANGER_files as _files
    точки = _files.точки_пространства(ev.serotonin, модуль)
    if точки is not None and имя not in точки:
        raise _нет_имени(serotonin, имя, имя_модуля, pos)
    if _handles.is_handle(модуль):
        член = (ev.type_registry.member(модуль._type_name, имя)
                if ev.type_registry is not None else None)
        if член is None:
            # 0.11.0: тип, который модуль отдаёт (`from PIL.Image import Image`), — значение.
            if _calls._экспорт(ev.type_registry, модуль._type_name, имя) is not None:
                return "значение", _calls.прочитать_свойство(
                    serotonin, ev.registry, ev.type_registry, модуль, имя)
            raise _нет_имени(serotonin, имя, имя_модуля, pos)
        if член.get("вид") == "свойство":
            return "значение", _calls.прочитать_свойство(
                serotonin, ev.registry, ev.type_registry, модуль, имя)
        return "функция", None
    getter = _methods.member_read_lookup(модуль, имя)
    if getter is not None:
        return "значение", getter(serotonin)
    if _methods.lookup(модуль, имя) is not None:
        return "функция", None
    raise _нет_имени(serotonin, имя, имя_модуля, pos)
