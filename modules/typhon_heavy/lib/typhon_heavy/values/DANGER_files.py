# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

"""Файлы СКРИПТА (0.9.0, флаг запуска `script_files`): `open`, объект файла, модули `os` и `os.path`.

Существуют только в прогоне с флагом. Без флага имён `open` (как функции) и `os` у скрипта нет —
работает прежний отказ, тексты не меняются.

# ─────────────── ⚠ ЕДИНСТВЕННАЯ ТОЧКА ───────────────

Все операции идут через `SafeFileSystem` прогона, построенную над ТЕМ ЖЕ слоем правил
(`RuledCore`), что у фасадов (`evaluator._собрать_fs`). Своей нормализации путей, своих проверок
прав и своего доступа к диску здесь нет и быть не должно: правила действуют сами, обхода не
появляется. Модуль отвечает за три вещи — язык (имена, аргументы, типы как в Python), цену и
тексты ошибок.

# ─────────────── ⚠ ЦЕНА ───────────────

Слои платят каждый за себя:

    оболочка milieu_fs     открытие, порции чтения/записи с эскалацией, листинг —
                           своими ценами, СЕРОТОНИНОМ ПРОГОНА (`ОрганизмСкрипта`)
    слой правил            проверка пути — своей ценой, тем же серотонином
    этот модуль            длина пути ДО любой работы с ним; байты чтения ДО чтения;
                           символы ДО кодирования; байты записи ДО записи

Прочитанное становится строкой языка. Её память — память языка, а в языке один регулятор —
серотонин, по единице за байт, как у склейки строк. Поэтому порция чтения ОПЛАЧЕНА ДО того, как
её прочли: файл в гигабайт выгорает по серотонину, а не по памяти процесса.

⚠ Порции растут от 4 КиБ вдвое до 1 МиБ. Не 1 МиБ сразу — иначе чтение файла в десять байт
стоило бы миллион; не 4 КиБ всегда — иначе большой файл платил бы оболочке цену порции тысячи
раз. Предоплата — не больше чем вдвое против прочитанного плюс пол в 4 КиБ (первая порция
оплачивается целиком, даже если файл короче: пол за обращение, как у всякой операции).

⚠ Ловушки, в которые здесь легко упасть (расчёт сам не смеет быть бомбой):

  * Буфер строки — НЕ склейка `буфер += порция`: строка в сотню мегабайт без переводов дала бы
    квадратичное копирование при линейной плате. Части копятся списком, склеиваются один раз.
  * Остаток буфера — НЕ срез `буфер[i:]` на каждой строке: мегабайтная порция из ста тысяч
    коротких строк копировалась бы сто тысяч раз. Остаток держится смещением.
  * Длина пути платится ДО нормализации: нормализация линейна по длине и не бесплатна.

# ─────────────── ⚠ ДВА МИРА ───────────────

Ответ скрипту не должен зависеть от того, что лежит в скрытом. Отсюда:

  * текст ошибки — из НАШЕЙ таблицы по `errno`, а не `strerror` исключения: оболочка, слой и ОС
    формулируют одно и то же по-разному («нет такого файла», «No such file or directory»), и
    скрипт различил бы скрытое и несуществующее сравнением строк;
  * путь в тексте — КАК НАПИСАЛ СКРИПТ, а не нормализованный: настоящая раскладка диска хоста
    в текст не попадает, и путь, взятый из исключения, не может её туда принести;
  * `exists/isfile/isdir` на любую ошибку отвечают `False` — как Python (`os.path.exists` глотает
    `OSError` и `ValueError`), и одинаково для скрытого и отсутствующего.

Кортизола у файлов скрипта нет: в Typhon он не используется, существует только ради библиотек.
"""

import codecs as _codecs
import errno as _errno
import ntpath as _ntpath
import posixpath as _posixpath
import re as _re
import sys as _sys

from ..errors import TyphonError, ErrorKind
from . import DANGER_argbind as _ab


# ═══════════════════════════════ ПРЕДЕЛЫ И ПОРОГИ ═══════════════════════════════

# ⚠ ОДНОВРЕМЕННО ОТКРЫТЫХ ФАЙЛОВ. Честный скрипт держит один-два (прочитать вход,
# записать выход), тяжело-честный — с десяток (слить несколько файлов). ×10 → 64 с запасом.
# Это не замена цене (цена открытия растёт с числом живых у оболочки), а атомарная заслонка:
# дескриптор — ресурс ОС, общий с хозяином, и выйти на её предел мы не должны раньше, чем
# скажем это скрипту его же языком.
MAX_OPEN_FILES = 64

# Длина пути. Типично десятки символов, тяжело-честно 4096 (PATH_MAX), ×10 → 40 тысяч. 16 бит.
_ПУТЬ_БИТ = 16

# Число имён в каталоге. Типично десятки, тяжело-честно сто тысяч (папка кадров видео),
# ×10 → миллион. 20 бит.
_ИМЕНА_БИТ = 20

# Порции чтения: от 4 КиБ вдвое до 1 МиБ (см. шапку).
_ПОРЦИЯ_ПЕРВАЯ = 4096
_ПОРЦИЯ_ПРЕДЕЛ = 1024 * 1024
_SYSTEM_NEWLINE = "\r\n" if _sys.platform == "win32" else "\n"

# Постоянный шаблон. Одним проходом ищет CRLF, одиночный CR или LF.
_КОНЕЦ_СТРОКИ = _re.compile(r"\r\n|[\r\n]")

# ⚠ ЦЕНА ОБРАЩЕНИЯ К ФАЙЛОВОЙ СИСТЕМЕ — за каждый вызов оболочки, ДО него. Выведена ЗАМЕРОМ
# плотности горения (отношение стресса в секунду к голому циклу), а не назначена: без неё `open`/`close`, `os.path.exists`, `os.listdir` жгли процессор втрое
# дешевле голого цикла (0.25–0.48) — то есть давали дешёвый способ тратить время машины.
# Время уходит на системные вызовы и на проверку правил (`lstat` по каждому звену пути), а
# оболочка и слой берут за это плоские единицы. 400 поднимает эти пути до 1.3–1.9.
#
# Проверка, что честному хватает: типичный скрипт делает десятки обращений,
# тяжело-честный — тысячи (пройти пять тысяч файлов с `exists` и `getsize`) → ~4 млн; ×10 —
# порядок запаса прогона. Кусается там, где начинается флуд.
_ЦЕНА_ОБРАЩЕНИЯ = 400

# Звено пути: проверка правил делает `lstat` на каждое (симлинк в середине). Плата за звено —
# за ту часть пути, что написал скрипт (базу выбрал хозяин). Замер: ~1.5 мкс на звено.
_ЦЕНА_ЗВЕНА = 16

# Имя в листинге: правило вычисляется для каждого имени (`filter_listing`). Замер: ~6 мкс на
# имя при отношении 0.31; 48 сверх строки имени поднимают путь выше единицы. За СКРЫТЫЕ имена
# не платится — цена обязана не зависеть от скрытого (два мира); их работа ограничена
# содержимым диска хозяина, а не входом скрипта.
_ЦЕНА_ИМЕНИ = 48

# Строковые функции `os.path` (join, basename…): разбор вызова дороже самой склейки. Замер:
# 0.43 без надбавки, 0.59–0.75 при 40; 80 доводят до уровня строковых методов языка и выше.
_ЦЕНА_СТРОКОВОЙ = 80

# Вызов метода файла (`read`, `readline`, `write`): разбор вызова, проверки, буфер. Замер:
# цикл `f.read(1)` / `f.write('ab')` давал 0.47–0.55 без надбавки — дешевле строковых
# методов. 24 на вызов поднимают выше единицы.
_ЦЕНА_ВЫЗОВА = 24

# Буфер записи. Без него каждое `f.write(line)` шло в оболочку отдельной порцией, а цена порции
# у оболочки ЭСКАЛИРУЕТ по её номеру (`_chunk_cost`): сто тысяч строк по одной стоили бы
# квадратично и выгорали на честном CSV. Python тоже буферизует запись.
_БУФЕР_ЗАПИСИ = 64 * 1024

# Длина пути в ТЕКСТЕ ошибки. Текст ошибки уезжает через границу процесса, и упаковка платит за
# длину; путь в десять мегабайт в сообщении — это не диагностика, а канал вывода.
_ПУТЬ_В_ТЕКСТЕ = 256


# ═══════════════════════════════ ОРГАНИЗМ ДЛЯ ОБОЛОЧКИ ═══════════════════════════════

class ОрганизмСкрипта:
    """Организм для `SafeFileSystem` файлов скрипта: серотонин — ПРОГОНА, кортизола нет.

    Оболочка milieu_fs зовёт три действия: `stress(n)`, `charge(n)`, `release(n)`.

      stress     списывает серотонин прогона. Без этого чтение файлов шло бы мимо запаса
                 скрипта, по своему отдельному счётчику оболочки.
      charge     ничего. В Typhon один регулятор — серотонин; память прочитанного уже
      release    оплачена побайтно этим модулем ДО чтения. Кортизол в Heavy существует только
                 ради библиотек фасадов, у скрипта его нет.

    ⚠ Цена от оболочки — ЧУЖОЕ число: целое или дробное (`1.05 ** живых`), и в принципе
    огромное. Перевод в целое не должен сам стать работой или исключением Python: сначала
    сравнение с остатком, потом перевод.
    """

    __slots__ = ("_serotonin",)

    def __init__(self, serotonin):
        self._serotonin = serotonin

    def stress(self, n):
        с = self._serotonin
        if isinstance(n, bool) or not isinstance(n, (int, float)):
            raise TypeError("цена оболочки — не число: %r" % (type(n).__name__,))
        if isinstance(n, int):
            if n.bit_length() > с.remaining.bit_length() or n >= с.remaining:
                с.stress(с.remaining)                # не по карману — выгорание (остаток → 0),
                return                               # без арифметики над n
            с.stress(n if n > 0 else 0)
            return
        if not (n < с.remaining):                    # ловит и NaN, и бесконечность
            с.stress(с.remaining)
            return
        с.stress(int(n) if n > 0 else 0)

    def charge(self, n):
        return None

    def release(self, n):
        return None


# ═══════════════════════════════ ОШИБКИ ═══════════════════════════════

# ⚠ ТЕКСТЫ — НАШИ, по имени errno, а не `strerror` исключения (см. «Два мира» в шапке). Номер
# показывается тот, что у ОС хозяина (`e.errno`) — так его показал бы Python на этой машине.
_ТЕКСТЫ = {
    "ENOENT": "No such file or directory",
    "EACCES": "Permission denied",
    "EPERM": "Operation not permitted",
    "EEXIST": "File exists",
    "ENOTDIR": "Not a directory",
    "EISDIR": "Is a directory",
    "ENOTEMPTY": "Directory not empty",
    "EXDEV": "Invalid cross-device link",
    "ENAMETOOLONG": "File name too long",
    "ELOOP": "Too many levels of symbolic links",
    "ENOSPC": "No space left on device",
    "EINVAL": "Invalid argument",
    "EMFILE": "Too many open files",
    "EROFS": "Read-only file system",
    "EBUSY": "Device or resource busy",
    "EFBIG": "File too large",
    "EIO": "Input/output error",
}

_КЛАССЫ = {
    "ENOENT": "FileNotFoundError",
    "EACCES": "PermissionError",
    "EPERM": "PermissionError",
    "EEXIST": "FileExistsError",
    "ENOTDIR": "NotADirectoryError",
    "EISDIR": "IsADirectoryError",
}

# Исключение без errno или с неизвестным — по классу. Порядок: сначала узкие.
_ПО_КЛАССУ = (
    (FileNotFoundError, "ENOENT"),
    (PermissionError, "EACCES"),
    (FileExistsError, "EEXIST"),
    (NotADirectoryError, "ENOTDIR"),
    (IsADirectoryError, "EISDIR"),
)

# ⚠ УТОЧНЕНИЯ ОТКАЗА от слоя правил («Permission denied: read-only»). Пропускаются в текст
# ТОЛЬКО из этого списка — все они литералы `fs_layer.py`, английские и о правилах, а не о
# содержимом. Любое другое уточнение (русское от оболочки, системное от ОС) отбрасывается: его
# формулировка могла бы различить миры.
_УТОЧНЕНИЯ = frozenset((
    "read-only",
    "write-only",
    "write-only: existing file may not be modified",
    "write-only: file already exists",
    "symbolic links are not allowed",
    "file has more than one name (hard link)",
    "core does not report link count and multi-link files are denied",
    "creating links is not allowed",
))


def _путь_для_текста(путь):
    if len(путь) > _ПУТЬ_В_ТЕКСТЕ:
        return repr(путь[:_ПУТЬ_В_ТЕКСТЕ]) + "..."
    return repr(путь)


def _имя_errno(e):
    номер = getattr(e, "errno", None)
    if isinstance(номер, int) and not isinstance(номер, bool):
        имя = _errno.errorcode.get(номер)
        if имя in _ТЕКСТЫ:
            return имя, номер
    for класс, имя in _ПО_КЛАССУ:
        if isinstance(e, класс):
            return имя, getattr(_errno, имя)
    return "EIO", _errno.EIO


def ошибка_файла(имя_errno, путь=None, путь2=None, уточнение=None, debug=None):
    """`TyphonError` вида `file` с текстом, как `str(исключение)` в Python, с классом впереди."""
    номер = getattr(_errno, имя_errno, None)
    if номер is None:
        номер = _errno.EIO
        имя_errno = "EIO"
    класс = _КЛАССЫ.get(имя_errno, "OSError")
    текст = "%s: [Errno %d] %s" % (класс, номер, _ТЕКСТЫ[имя_errno])
    if уточнение:
        текст += ": " + уточнение
    if путь is not None:
        текст += ": " + _путь_для_текста(путь)
        if путь2 is not None:
            текст += " -> " + _путь_для_текста(путь2)
    return TyphonError(ErrorKind.FILE, текст, None, debug=debug, guest_type=класс)


def _перевести(e, путь, путь2=None):
    """Исключение оболочки/слоя/ОС → ошибка скрипта. Только `OSError` и `ValueError`.

    `debug` — для хозяина: там тип и текст исходного исключения (в том числе нормализованный
    путь). Через границу процесса он у вида `file` НЕ едет (`pool/message.py`).
    """
    подробность = "%s: %s" % (type(e).__name__, e)
    if isinstance(e, OSError):
        имя, _ = _имя_errno(e)
        уточнение = None
        if имя == "EACCES":
            сообщение = e.strerror if isinstance(e.strerror, str) else ""
            префикс = "Permission denied: "
            if сообщение.startswith(префикс) and сообщение[len(префикс):] in _УТОЧНЕНИЯ:
                уточнение = сообщение[len(префикс):]
        return ошибка_файла(имя, путь, путь2, уточнение, debug=подробность)
    # ValueError от нормализации (компонент длиннее предела, зарезервированное имя Windows,
    # путь длиннее предела ядра): Python в таких случаях получает от ОС EINVAL / ENAMETOOLONG.
    # Различать их по русскому тексту ядра нельзя (два мира), поэтому один ответ.
    return ошибка_файла("EINVAL", путь, путь2, debug=подробность)


def _предел_оболочки(e):
    """Потолки `Milieu` (байты, число записей) — исключение оболочки без общего базового класса."""
    return type(e).__name__ == "ПределПревышен"


def _через_оболочку(путь, действие, путь2=None, serotonin=None):
    """Вызвать оболочку, переводя её исключения. `TyphonError` (выгорание) проходит как есть.

    `serotonin` — плата за обращение (`_ЦЕНА_ОБРАЩЕНИЯ`) ДО вызова. Без него — только при
    сносе прогона, где платить уже нечем и не за что.
    """
    if serotonin is not None:
        serotonin.stress(_ЦЕНА_ОБРАЩЕНИЯ)
    try:
        return действие()
    except TyphonError:
        raise
    except (OSError, ValueError) as e:
        raise _перевести(e, путь, путь2)
    except Exception as e:
        if _предел_оболочки(e):
            raise ошибка_файла("EFBIG", путь, debug="%s: %s" % (type(e).__name__, e))
        raise


def _ошибка_типа(текст):
    return TyphonError(ErrorKind.TYPE, текст, guest_type='TypeError')


def _ошибка_значения(текст):
    return TyphonError(ErrorKind.VALUE, текст)


def _имя_типа_значения(v):
    from . import DANGER_ops as _ops
    return _ops.type_name(v)


def _оплатить_путь(serotonin, путь, функция, аргумент="path"):
    """Путь: тип, нулевой байт, длина — и плата за длину ДО любой работы с путём."""
    if not isinstance(путь, str):
        raise _ошибка_типа("%s: %s should be string, not %s"
                           % (функция, аргумент, _имя_типа_значения(путь)))
    serotonin.stress(1)
    serotonin.stress_magnitude(len(путь), _ПУТЬ_БИТ)
    serotonin.stress(len(путь))
    if "\x00" in путь:
        raise _ошибка_значения("%s: embedded null character in %s" % (функция, аргумент))
    # Звенья: счёт разделителей линеен по длине, а длина уже оплачена строкой выше. Цена звена
    # — повтором списания, а не произведением (каждая капля отдельно); каждое
    # списание не больше длины пути, уже прошедшей гейт.
    косых = путь.count("/")
    обратных = путь.count("\\")
    for _ in range(_ЦЕНА_ЗВЕНА):
        serotonin.stress(косых)
        serotonin.stress(обратных)


def _связать(serotonin, имя, spec, args, kwargs):
    """`argbind.bind`, добитый умолчаниями до полной длины спецификации."""
    связанные = _ab.bind(serotonin, имя, spec, args, kwargs)
    return tuple(связанные) + tuple(п[3] for п in spec[len(связанные):])


# ═══════════════════════════════ КОНТЕКСТ ПРОГОНА ═══════════════════════════════

class ФайлыПрогона:
    """Всё файловое одного прогона: оболочка, рабочая папка, живые файлы, модули.

    Живёт ровно прогон: создаётся в `evaluator.__run_internal`, сносится в его `finally`
    (`закрыть_всё`). Значения, которые получает скрипт (`ScriptFile`, `OsModule`), держат ссылку
    сюда; наружу они не уезжают — граница их не перевозит.
    """

    __slots__ = ("sfs", "живые", "os", "os_path", "_пути")

    def __init__(self, sfs):
        self.sfs = sfs
        self.живые = {}
        self.os = OsModule(self)
        self.os_path = OsPathModule(self)
        # ⚠ Правила строк путей — как у Python НА ЭТОЙ МАШИНЕ: на Windows `os.path` — это
        # `ntpath`. Тот же признак платформы, что у слоя правил (`регистр_без_различия`).
        self._пути = _ntpath if _sys.platform.startswith("win") else _posixpath

    def вылить_буферы(self, serotonin):
        """Перед любым обращением скрипта к файловой системе — вылить буферы записи.

        ⚠ Без этого буфер записи был бы виден скрипту: `open(p, 'w').write(s)` без `close()`
        (идиома, которую модель пишет постоянно — в CPython файл закрывается сам, по счётчику
        ссылок) и следом `open(p).read()` или `os.path.getsize(p)` видели бы пустой файл.
        Здесь объект живёт до конца прогона, поэтому согласованность держится так: всё, что
        скрипт записал, лежит в файле к моменту, когда он смотрит на файловую систему снова.
        Плата — обращение за каждый вылитый буфер; пустые не стоят ничего, кроме перебора
        живых (не больше `MAX_OPEN_FILES`).
        """
        for файл in list(self.живые.values()):
            if файл._запись:
                файл._вылить(serotonin)

    def закрыть_всё(self):
        """Снос: закрыть всё, что скрипт не закрыл. Без платы и без исключений наружу.

        ⚠ Каждый файл — отдельно, сбой одного не оставляет открытыми остальные. Оболочка при
        закрытии сначала закрывает дескриптор ядра, потом списывает цену — выгорание на сносе
        дескриптор уже не держит.
        """
        for файл in list(self.живые.values()):
            файл.снести()
        self.живые.clear()
        try:
            self.sfs.close_all()
        except BaseException:
            pass


# ═══════════════════════════════ open ═══════════════════════════════

_РЕЖИМЫ_ЗДЕСЬ = "r, w, a, x, rb, wb, ab, xb"


def _разобрать_режим(режим):
    """Режим Python → (буква действия, двоичный ли). Отказы — текстами Python."""
    if not isinstance(режим, str):
        raise _ошибка_типа("open() argument 'mode' must be str, not %s"
                           % _имя_типа_значения(режим))
    if len(режим) > 8:
        raise _ошибка_значения("invalid mode: %s" % _путь_для_текста(режим))
    буквы = set(режим)
    действия = буквы & set("rwax")
    if (len(буквы) != len(режим) or not буквы <= set("rwaxbt+") or len(действия) != 1
            or ("b" in буквы and "t" in буквы)):
        raise _ошибка_значения("invalid mode: %r" % режим)
    if "+" in буквы:
        raise TyphonError(
            ErrorKind.PYTHON_MISMATCH,
            "mode %r is not available here: a file is opened either for reading or for "
            "writing. Modes here: %s" % (режим, _РЕЖИМЫ_ЗДЕСЬ), None, mismatch="file-mode")
    return действия.pop(), "b" in буквы


def _кодировка(encoding, двоичный, действие):
    if двоичный:
        if encoding is not None:
            raise _ошибка_значения("binary mode doesn't take an encoding argument")
        return None
    if encoding is None:
        return "utf-8"
    if not isinstance(encoding, str):
        raise _ошибка_типа("open() argument 'encoding' must be str or None, not %s"
                           % _имя_типа_значения(encoding))
    имя = encoding.lower().replace("_", "-") if len(encoding) <= 32 else ""
    if имя in ("utf-8", "utf8"):
        return "utf-8"
    if имя in ("utf-8-sig", "utf8-sig"):
        if действие != "r":
            raise _ошибка_значения(
                "encoding 'utf-8-sig' is available here for reading only; write with 'utf-8'")
        return "utf-8-sig"
    raise _ошибка_значения(
        "unknown encoding: %s. Files are read and written as utf-8 here; open with 'rb' to "
        "get the raw bytes" % _путь_для_текста(encoding))


_SPEC_OPEN = [_ab.req("file"), _ab.opt("mode", "r"), _ab.opt("buffering", -1),
              _ab.opt("encoding", None), _ab.opt("errors", None), _ab.opt("newline", None)]


def открыть(ctx, serotonin, args, kwargs):
    """`open(file, mode='r', buffering=-1, encoding=None, errors=None, newline=None)`."""
    serotonin.stress(1)
    путь, режим, buffering, encoding, errors, newline = _связать(
        serotonin, "open", _SPEC_OPEN, args, kwargs)
    if not isinstance(путь, str):
        raise _ошибка_типа("expected str, bytes or os.PathLike object, not %s"
                           % _имя_типа_значения(путь))
    действие, двоичный = _разобрать_режим(режим)
    кодировка = _кодировка(encoding, двоичный, действие)
    if buffering != -1 or isinstance(buffering, bool):
        raise _ошибка_значения("open(): buffering is not available here; leave it out")
    if errors is not None and errors != "strict":
        raise _ошибка_значения("open(): errors=%s is not available here; only 'strict'"
                               % _путь_для_текста(errors) if isinstance(errors, str)
                               else "open(): errors must be a string")
    if newline is not None:
        if not isinstance(newline, str):
            raise _ошибка_типа("open() argument 'newline' must be str or None, not %s"
                               % _имя_типа_значения(newline))
        if двоичный:
            raise TyphonError(ErrorKind.VALUE, "binary mode doesn't take a newline argument",
                              guest_type="ValueError")
        if len(newline) > 2 or newline not in ("", "\n", "\r", "\r\n"):
            raise TyphonError(ErrorKind.VALUE,
                              "open(): newline must be None, '', '\\n', '\\r', or '\\r\\n'",
                              guest_type="ValueError")
    _оплатить_путь(serotonin, путь, "open", "file")
    if not путь:
        raise ошибка_файла("ENOENT", путь)
    if len(ctx.живые) >= MAX_OPEN_FILES:
        raise ошибка_файла("EMFILE", путь)
    ctx.вылить_буферы(serotonin)
    sfs = ctx.sfs
    if действие == "r":
        # ⚠ Каталог на чтение: `os.open` на Linux его откроет, и отказ пришёл бы только на
        # первом `read` — не там, где его ждёт автор, знающий Python. Спрашиваем заранее; на
        # скрытом и отсутствующем `is_dir` падает той же ошибкой, что дал бы `open`.
        if _через_оболочку(путь, lambda: sfs.is_dir(путь), serotonin=serotonin):
            raise ошибка_файла("EISDIR", путь)
    fo = _через_оболочку(путь, lambda: sfs.open(путь, действие + "b"), serotonin=serotonin)
    файл = ScriptFile(ctx, fo, путь, режим, действие, двоичный, кодировка, newline)
    ctx.живые[id(файл)] = файл
    return файл


# ═══════════════════════════════ ОБЪЕКТ ФАЙЛА ═══════════════════════════════

class ScriptFile:
    """Открытый файл скрипта. Объектоподобное значение: равен только себе."""

    __slots__ = ("_ctx", "_fo", "_имя", "_режим", "_действие", "_двоичный", "_кодировка",
                 "_закрыт", "_буфер", "_поз", "_декодер", "_хвост_r", "_конец", "_порция",
                 "_запись", "_в_записи", "_newline", "_поиск_оплачен")

    def __init__(self, ctx, fo, имя, режим, действие, двоичный, кодировка, newline=None):
        self._ctx = ctx
        self._fo = fo
        self._имя = имя
        self._режим = режим
        self._действие = действие
        self._двоичный = двоичный
        self._кодировка = кодировка
        self._закрыт = False
        self._буфер = b"" if двоичный else ""
        self._поз = 0
        self._декодер = (None if двоичный
                         else _codecs.getincrementaldecoder(кодировка)("strict"))
        self._хвост_r = False
        self._newline = newline
        self._поиск_оплачен = False
        self._конец = False
        self._порция = _ПОРЦИЯ_ПЕРВАЯ
        self._запись = []                     # буфер записи: куски байтов, оплаченные
        self._в_записи = 0

    # ── имя типа: как в Python ──

    @property
    def имя_типа(self):
        if not self._двоичный:
            return "TextIOWrapper"
        return "BufferedReader" if self._действие == "r" else "BufferedWriter"

    # ── проверки ──

    def _открыт(self):
        if self._закрыт:
            raise TyphonError(ErrorKind.VALUE, "I/O operation on closed file.", guest_type="ValueError")

    def _читаемый(self):
        self._открыт()
        if self._действие != "r":
            raise ошибка_файла_операции("not readable")

    def _пишущий(self):
        self._открыт()
        if self._действие == "r":
            raise ошибка_файла_операции("not writable")

    # ── чтение ──

    def _налить(self, serotonin):
        """Дочитать порцию в буфер. Буфер к этому моменту израсходован. False — конец файла.

        Плата: обращение и байты ДО чтения (память строки языка), в текстовом режиме ещё раз
        байты ДО декодирования (декодирование и перевод строк — отдельная работа, свой
        компонент).

        ⚠ Порция — ВСЕГДА целая, даже если просили `read(1)`: чтение буферизовано, как в
        Python. Без этого цикл `f.read(1)` ходил бы в оболочку на каждый байт, и цена порции
        оболочки (эскалирующая по номеру) делала бы честный разбор побайтно квадратичным.
        """
        if self._конец:
            return False
        размер = self._порция
        if self._порция < _ПОРЦИЯ_ПРЕДЕЛ:
            self._порция *= 2
        serotonin.stress(размер)
        данные = _через_оболочку(self._имя, lambda: self._fo.read(размер),
                                 serotonin=serotonin)
        if not isinstance(данные, bytes):
            raise TypeError("оболочка вернула не bytes")
        if len(данные) > размер:
            raise ValueError("оболочка вернула больше, чем просили")
        if not данные:
            self._конец = True
        self._поиск_оплачен = False
        if self._двоичный:
            self._буфер, self._поз = данные, 0
            return bool(данные)
        serotonin.stress(len(данные))
        try:
            текст = self._декодер.decode(данные, final=self._конец)
        except UnicodeDecodeError as e:
            raise _ошибка_значения(
                "UnicodeDecodeError: %s. Open the file with 'rb' to read raw bytes" % e)
        if self._newline in (None, ""):
            текст = self._универсальная_порция(serotonin, текст)
        self._буфер, self._поз = текст, 0
        return bool(текст) or not self._конец

    def _универсальная_порция(self, serotonin, текст):
        """CR в конце порции ждёт следующий символ, чтобы узнать, входит ли он в CRLF."""
        if self._хвост_r:
            serotonin.stress(len(текст))
            serotonin.stress(1)
            текст = "\r" + текст
            self._хвост_r = False
        if текст.endswith("\r") and not self._конец:
            serotonin.stress(len(текст) - 1)
            текст = текст[:-1]
            self._хвост_r = True
        if self._newline is None:
            serotonin.stress(len(текст))
            if "\r" in текст:
                serotonin.stress(len(текст))             # поиск пар CRLF
                serotonin.stress(len(текст))             # результат первой замены
                текст = текст.replace("\r\n", "\n")
                serotonin.stress(len(текст))             # поиск одиночных CR
                serotonin.stress(len(текст))             # результат второй замены
                текст = текст.replace("\r", "\n")
        return текст

    def _фрагмент(self, serotonin, конец):
        serotonin.stress(конец - self._поз)            # копия части буфера
        serotonin.stress(1)                           # место в списке частей
        фрагмент = self._буфер[self._поз:конец]
        self._поз = конец
        return фрагмент

    def _соединить(self, serotonin, части):
        пусто = b"" if self._двоичный else ""
        if not части:
            return пусто
        if len(части) == 1:
            return части[0]
        serotonin.stress(len(части))                  # обход частей перед оценкой размера
        serotonin.stress(sum(map(len, части)))        # память для объединённого результата
        return пусто.join(части)

    def прочитать(self, serotonin, n):
        """`read(n)`: n единиц (символов в тексте, байтов в двоичном); None/отрицательное — всё."""
        self._читаемый()
        части = []
        нужно = n
        while нужно is None or нужно > 0:
            буфер, поз = self._буфер, self._поз
            if поз < len(буфер):
                взять = len(буфер) - поз
                if нужно is not None:
                    взять = min(взять, нужно)
                    нужно -= взять
                части.append(self._фрагмент(serotonin, поз + взять))
                continue
            if not self._налить(serotonin):
                break
        return self._соединить(serotonin, части)

    def строка(self, serotonin):
        """`readline()`: до перевода строки включительно; пустое значение — конец файла."""
        self._читаемый()
        разделитель = b"\n" if self._двоичный else (self._newline or "\n")
        части = []
        while True:
            буфер, поз = self._буфер, self._поз
            if поз < len(буфер):
                # В явном режиме CRLF read(n) может вернуть CR сразу. Проверяем стык
                # только с фрагментом, который прочитал ЭТОТ вызов readline().
                if разделитель == "\r\n" and части and части[-1].endswith("\r") and буфер[поз] == "\n":
                    serotonin.stress(1)
                    части.append("\n")
                    self._поз = поз + 1
                    break
                конец = self._найти_конец(serotonin, буфер, поз, разделитель)
                if конец is not None:
                    части.append(self._фрагмент(serotonin, конец))
                    break
                части.append(self._фрагмент(serotonin, len(буфер)))
            if not self._налить(serotonin):
                break
        return self._соединить(serotonin, части)

    def _найти_конец(self, serotonin, буфер, поз, разделитель):
        # Поиск оплачивается до первого просмотра оставшегося буфера.
        # Следующие строки продолжают с уже оплаченного монотонно растущего смещения.
        if not self._поиск_оплачен:
            serotonin.stress(len(буфер) - поз)
            self._поиск_оплачен = True
        if self._newline == "":
            найдено = _КОНЕЦ_СТРОКИ.search(буфер, поз)
            return None if найдено is None else найдено.end()
        начало = буфер.find(разделитель, поз)
        return None if начало < 0 else начало + len(разделитель)

    def строки(self, serotonin):
        """`readlines()` и перебор: список строк. Каждая строка оплачена при чтении."""
        out = []
        while True:
            serotonin.stress(1)                       # шаг перебора — работа, даже пустой
            s = self.строка(serotonin)
            if not s:
                return out
            out.append(s)

    def поток(self, serotonin):
        """`for line in f` — лениво, строка за строкой."""
        while True:
            serotonin.stress(1)
            s = self.строка(serotonin)
            if not s:
                return
            yield s

    # ── запись ──

    def записать(self, serotonin, данные):
        self._пишущий()
        if self._двоичный:
            if not isinstance(данные, bytes):
                raise _ошибка_типа("a bytes-like object is required, not '%s'"
                                   % _имя_типа_значения(данные))
            байты = данные
            ответ = len(данные)
        else:
            if not isinstance(данные, str):
                raise _ошибка_типа("write() argument must be str, not %s"
                                   % _имя_типа_значения(данные))
            ответ = len(данные)
            разделитель = _SYSTEM_NEWLINE if self._newline is None else self._newline
            if разделитель in ("\r", "\r\n"):
                if разделитель == "\r\n":
                    serotonin.stress(ответ)               # счёт будущих дополнительных CR
                    прибавка = данные.count("\n")
                    serotonin.stress(прибавка)
                serotonin.stress(ответ)                   # проход замены
                serotonin.stress(ответ)                   # исходная длина результата
                данные = данные.replace("\n", разделитель)
            serotonin.stress(len(данные))             # кодирование — до него
            try:
                байты = данные.encode("utf-8", "strict")
            except UnicodeEncodeError as e:
                raise _ошибка_значения("UnicodeEncodeError: %s" % e)
        serotonin.stress(len(байты))                  # запись — до неё
        # В буфер; в оболочку — порцией, когда набралось (см. `_БУФЕР_ЗАПИСИ`).
        self._запись.append(байты)
        self._в_записи += len(байты)
        if self._в_записи >= _БУФЕР_ЗАПИСИ:
            self._вылить(serotonin)
        return ответ

    def _вылить(self, serotonin):
        """Отдать буфер записи оболочке. Байты оплачены при `write`; здесь — обращение.

        Буфер очищается ДО обращения: упади запись (диск полон, предел оболочки), повторно
        те же байты не пойдут — как у Python, ошибка записи теряет буфер.
        """
        if not self._запись:
            return
        данные = b"".join(self._запись)
        self._запись = []
        self._в_записи = 0
        _через_оболочку(self._имя, lambda: self._fo.write(данные), serotonin=serotonin)

    def записать_строки(self, serotonin, строки):
        from . import DANGER_ops as _ops
        for s in _ops.iter_elements(serotonin, строки):
            self.записать(serotonin, s)
        return None

    def закрыть(self, serotonin):
        """Идемпотентно, как в Python: второй `close()` — ничего."""
        serotonin.stress(1)
        if self._закрыт:
            return None
        self._закрыт = True
        self._ctx.живые.pop(id(self), None)
        try:
            self._вылить(serotonin)
        finally:
            # Дескриптор закрывается, даже если запись буфера упала: иначе он висел бы до
            # сноса прогона.
            _через_оболочку(self._имя, self._fo.close, serotonin=serotonin)
        return None

    def сбросить(self, serotonin):
        self._открыт()
        serotonin.stress(1)
        self._вылить(serotonin)
        _через_оболочку(self._имя, self._fo.flush, serotonin=serotonin)
        return None

    def снести(self):
        """Снос прогона: вылить буфер, если получится, и закрыть. Без платы, без исключений.

        ⚠ Буфер выливается и при сносе после ошибки — как Python выливает буферы на выходе
        интерпретатора: автор, записавший строки до падения, ждёт их в файле. Но цена порции
        оболочки идёт серотонином прогона, и на выгоревшем запись не состоится — тогда буфер
        теряется. Дескриптор закрывается в любом случае.
        """
        self._закрыт = True
        try:
            if self._запись:
                данные = b"".join(self._запись)
                self._запись = []
                self._fo.write(данные)
        except BaseException:
            pass
        try:
            self._fo.close()
        except BaseException:
            pass

    def render(self):
        if self._двоичный:
            return "<_io.%s name=%s>" % (self.имя_типа, _путь_для_текста(self._имя))
        return "<_io.TextIOWrapper name=%s mode=%r encoding=%r>" % (
            _путь_для_текста(self._имя), self._режим, self._кодировка)


# ═══════════════════════ ЖЕТОН ФАЙЛА ДЛЯ ФАСАДА (0.10.0) ═══════════════════════
#
# Файл скрипта, переданный методу пакета, приходит фасаду ЖЕТОНОМ (`facade_kit.ScriptFileToken`),
# а не самим объектом: внутри файла — файловая система прогона. Жетон живёт ровно вызов.
#
# Каждый слой платит сам (ТЗ 5.3):
#   серотонин прогона — обращение и каждый байт ДО чтения/записи, как у скрипта (это делает
#                       сам файл: `_налить`, `записать`);
#   кортизол фасада   — `n` байт ДО чтения: прочитанное ложится в память фасада. Лишнее
#                       (прочитано меньше `n`) сразу отпускается; остальное отпускает фасад.

_ЖЕТОНЫ = []        # выданные в идущем вызове фасада (вызовы фасада не вкладываются)


class _ДоступЖетона(object):
    __slots__ = ("_файл", "_serotonin", "_организм", "_жив")

    def __init__(self, файл, serotonin, организм):
        self._файл = файл
        self._serotonin = serotonin
        self._организм = организм
        self._жив = True

    def _проверить(self):
        if not self._жив:
            raise TyphonError(ErrorKind.FACADE, "the file can be used only during the call",
                              None, debug="фасад держит жетон файла после возврата из вызова")

    def прочитать(self, n):
        self._проверить()
        с = self._serotonin
        с.stress(_ЦЕНА_ВЫЗОВА)                                  # обращение
        с.stress_magnitude(n, 32)                              # гейт по разрядности n
        if self._организм is not None:
            self._организм.charge(n)                           # кортизол фасада ДО чтения
        данные = self._файл.прочитать(с, n)
        if self._организм is not None and len(данные) < n:
            self._организм.release(n - len(данные))            # заряжено с запасом — лишнее назад
        return данные

    def записать(self, данные):
        self._проверить()
        self._serotonin.stress(_ЦЕНА_ВЫЗОВА)
        return self._файл.записать(self._serotonin, данные)

    def имя(self):
        self._проверить()
        return self._файл._имя


def выдать_жетон(serotonin, файл):
    """Файл скрипта → жетон для фасада. Только двоичный и открытый."""
    serotonin.stress(1)
    if not файл._двоичный:
        raise TyphonError(
            ErrorKind.TYPE,
            "a package method takes a file opened in binary mode: open it with 'rb' or 'wb'",
            None)
    файл._открыт()
    from .. import facade_kit as _kit
    from . import DANGER_protocol as _протокол
    milieu = _протокол.milieu_прогона()
    доступ = _ДоступЖетона(файл, serotonin, milieu.organism if milieu is not None else None)
    _ЖЕТОНЫ.append(доступ)
    return _kit.ScriptFileToken(доступ)


def отметка_жетонов():
    return len(_ЖЕТОНЫ)


def погасить_жетоны(отметка):
    """После вызова фасада: выданные в нём жетоны мертвы."""
    while len(_ЖЕТОНЫ) > отметка:
        _ЖЕТОНЫ.pop()._жив = False


def ошибка_файла_операции(что):
    """`io.UnsupportedOperation` — в Python наследник и `OSError`, и `ValueError`."""
    return TyphonError(ErrorKind.FILE, "UnsupportedOperation: %s" % что, guest_type="OSError")


def _нет_здесь(полное, доступно):
    return TyphonError(
        ErrorKind.PYTHON_MISMATCH,
        "`%s` is not available here; available: %s" % (полное, доступно), None,
        mismatch="file-op")


def _м_read(serotonin, f, args, kwargs):
    serotonin.stress(_ЦЕНА_ВЫЗОВА)
    (n,) = _связать(serotonin, "read", [_ab.opt("size", -1)], args, kwargs)
    if n is None:
        return f.прочитать(serotonin, None)
    if isinstance(n, bool) or not isinstance(n, int):
        raise _ошибка_типа("argument should be integer or None, not '%s'"
                           % _имя_типа_значения(n))
    return f.прочитать(serotonin, None if n < 0 else n)


def _м_readline(serotonin, f, args, kwargs):
    serotonin.stress(_ЦЕНА_ВЫЗОВА)
    _связать(serotonin, "readline", [], args, kwargs)
    return f.строка(serotonin)


def _м_readlines(serotonin, f, args, kwargs):
    _связать(serotonin, "readlines", [], args, kwargs)
    f._читаемый()
    return f.строки(serotonin)


def _м_write(serotonin, f, args, kwargs):
    serotonin.stress(_ЦЕНА_ВЫЗОВА)
    (данные,) = _связать(serotonin, "write", [_ab.req("s", kw_ok=False)], args, kwargs)
    return f.записать(serotonin, данные)


def _м_writelines(serotonin, f, args, kwargs):
    (строки,) = _связать(serotonin, "writelines", [_ab.req("lines", kw_ok=False)], args, kwargs)
    f._пишущий()
    return f.записать_строки(serotonin, строки)


def _м_close(serotonin, f, args, kwargs):
    _связать(serotonin, "close", [], args, kwargs)
    return f.закрыть(serotonin)


def _м_flush(serotonin, f, args, kwargs):
    _связать(serotonin, "flush", [], args, kwargs)
    return f.сбросить(serotonin)


_МЕТОДЫ_ФАЙЛА = {
    "read": _м_read, "readline": _м_readline, "readlines": _м_readlines,
    "write": _м_write, "writelines": _м_writelines, "close": _м_close, "flush": _м_flush,
}

# Есть в Python, но не здесь — отказ с перечнем, а не «нет атрибута»: автор, знающий Python,
# иначе ищет опечатку там, где её нет.
_НЕТ_У_ФАЙЛА = ("seek", "tell", "truncate", "fileno", "readinto", "detach", "isatty",
                "readable", "writable", "seekable", "reconfigure", "buffer", "encoding",
                "errors", "newlines", "peek", "read1")


def _член_файла(f, имя):
    if имя == "name":
        return f._имя
    if имя == "mode":
        return f._режим
    if имя == "closed":
        return f._закрыт
    return None


# ═══════════════════════════════ МОДУЛИ os И os.path ═══════════════════════════════

class OsModule:
    __slots__ = ("_ctx",)

    def __init__(self, ctx):
        self._ctx = ctx


class OsPathModule:
    __slots__ = ("_ctx",)

    def __init__(self, ctx):
        self._ctx = ctx


def _ос_listdir(serotonin, mod, args, kwargs):
    (путь,) = _связать(serotonin, "listdir", [_ab.opt("path", ".")], args, kwargs)
    _оплатить_путь(serotonin, путь, "listdir")
    mod._ctx.вылить_буферы(serotonin)
    sfs = mod._ctx.sfs
    имена = _через_оболочку(путь, lambda: sfs.listdir(путь), serotonin=serotonin)
    имена = list(имена)
    serotonin.stress(1)
    serotonin.stress_magnitude(len(имена), _ИМЕНА_БИТ)
    serotonin.stress(len(имена))
    # ⚠ Порядок — СОРТИРОВКА, а не порядок ядра. В Python он произволен, а здесь обязан быть
    # одинаковым от прогона к прогону: порядок каталога на диске зависит от истории создания
    # файлов, в том числе скрытых, и протащил бы её в ответ. Цена сортировки — n·log n:
    # по log n на имя, отдельным списанием на каждое (без произведения).
    разряды = len(имена).bit_length()
    for имя in имена:
        if not isinstance(имя, str):
            raise TypeError("ядро вернуло имя не строкой")
        serotonin.stress(len(имя))                    # имя — строка языка
        serotonin.stress(разряды)                     # его доля сортировки
        serotonin.stress(_ЦЕНА_ИМЕНИ)                 # правило, вычисленное для него слоем
    имена.sort()
    return имена


def _ос_mkdir(serotonin, mod, args, kwargs):
    путь, режим = _связать(serotonin, "mkdir", [_ab.req("path"), _ab.opt("mode", 0o777)],
                           args, kwargs)
    _режим_каталога(режим, "mkdir")
    _оплатить_путь(serotonin, путь, "mkdir")
    mod._ctx.вылить_буферы(serotonin)
    sfs = mod._ctx.sfs
    _через_оболочку(путь, lambda: sfs.mkdir(путь), serotonin=serotonin)
    return None


def _режим_каталога(режим, функция):
    if режим != 0o777 or isinstance(режим, bool):
        raise _ошибка_значения("%s(): mode is not available here; leave it out" % функция)


def _ос_makedirs(serotonin, mod, args, kwargs):
    путь, режим, exist_ok = _связать(
        serotonin, "makedirs", [_ab.req("name"), _ab.opt("mode", 0o777), _ab.opt("exist_ok", False)],
        args, kwargs)
    _режим_каталога(режим, "makedirs")
    if not isinstance(exist_ok, bool):
        raise _ошибка_типа("makedirs(): exist_ok must be True or False here")
    _оплатить_путь(serotonin, путь, "makedirs", "name")
    mod._ctx.вылить_буферы(serotonin)
    sfs = mod._ctx.sfs
    _через_оболочку(путь, lambda: sfs.makedirs(путь, exist_ok=exist_ok), serotonin=serotonin)
    return None


def _ос_remove(serotonin, mod, args, kwargs):
    (путь,) = _связать(serotonin, "remove", [_ab.req("path")], args, kwargs)
    _оплатить_путь(serotonin, путь, "remove")
    mod._ctx.вылить_буферы(serotonin)
    sfs = mod._ctx.sfs
    _через_оболочку(путь, lambda: sfs.remove(путь), serotonin=serotonin)
    return None


def _ос_rename(serotonin, mod, args, kwargs):
    src, dst = _связать(serotonin, "rename", [_ab.req("src"), _ab.req("dst")], args, kwargs)
    _оплатить_путь(serotonin, src, "rename", "src")
    _оплатить_путь(serotonin, dst, "rename", "dst")
    mod._ctx.вылить_буферы(serotonin)
    sfs = mod._ctx.sfs
    _через_оболочку(src, lambda: sfs.rename(src, dst), dst, serotonin=serotonin)
    return None


def _ос_getcwd(serotonin, mod, args, kwargs):
    _связать(serotonin, "getcwd", [], args, kwargs)
    база = mod._ctx.sfs.getcwd()
    serotonin.stress(len(база))
    return база


def _ос_chdir(serotonin, mod, args, kwargs):
    (path,) = _связать(serotonin, "chdir", [_ab.req("path")], args, kwargs)
    _оплатить_путь(serotonin, path, "chdir")
    if not path:
        raise ошибка_файла("ENOENT", path)
    mod._ctx.вылить_буферы(serotonin)
    _через_оболочку(path, lambda: mod._ctx.sfs.chdir(path), serotonin=serotonin)


def _ос_walk(serotonin, mod, args, kwargs):
    top, topdown, onerror, followlinks = _связать(
        serotonin, "walk", [_ab.req("top"), _ab.opt("topdown", True), _ab.opt("onerror", None),
                            _ab.opt("followlinks", False)], args, kwargs)
    _оплатить_путь(serotonin, top, "walk", "top")
    if topdown is not True or onerror is not None or followlinks is not False:
        raise _ошибка_значения("walk supports topdown=True, onerror=None and followlinks=False")
    from .DANGER_lazy import LazySeq
    return LazySeq("walk", mod._ctx, top)


def stream_walk(serotonin, ctx, top):
    if not top:
        return
    ctx.вылить_буферы(serotonin)
    root = _через_оболочку(top, lambda: ctx.sfs.abspath(top), serotonin=serotonin)
    rows = ctx.sfs.walk(root)
    end = object()
    while True:
        row = _через_оболочку(top, lambda: next(rows, end), serotonin=serotonin)
        if row is end:
            return
        path, dirs, files = row
        # The filesystem returns canonical addresses. Preserve the caller's top in displayed names.
        tail = path[len(root.rstrip("/")):].lstrip("/")
        display = ctx._пути.join(top, *tail.split("/")) if tail else top
        serotonin.stress(len(display))
        for names in (dirs, files):
            serotonin.stress_magnitude(len(names), _ИМЕНА_БИТ)
            for name in names:
                serotonin.stress(1 + len(name) + len(names).bit_length())
            names.sort()
        allowed = set(dirs)
        visible = list(dirs)
        yield display, visible, files
        # Only the listed children may be scheduled, once each, in the chosen order.
        dirs.clear()
        for name in reversed(visible):
            serotonin.stress(1)
            if isinstance(name, str):
                serotonin.stress(len(name))
                if name in allowed:
                    dirs.append(name)
                    allowed.remove(name)


_ФУНКЦИИ_OS = {
    "chdir": _ос_chdir, "walk": _ос_walk,
    "listdir": _ос_listdir, "mkdir": _ос_mkdir, "makedirs": _ос_makedirs,
    "remove": _ос_remove, "rename": _ос_rename, "getcwd": _ос_getcwd,
}
_ДОСТУПНО_OS = "os.path, " + ", ".join("os.%s" % и for и in sorted(_ФУНКЦИИ_OS))


def _проверка_пути(serotonin, mod, args, kwargs, функция, вопрос):
    (путь,) = _связать(serotonin, функция, [_ab.req("path")], args, kwargs)
    _оплатить_путь(serotonin, путь, функция)
    mod._ctx.вылить_буферы(serotonin)
    sfs = mod._ctx.sfs
    serotonin.stress(_ЦЕНА_ОБРАЩЕНИЯ)
    # ⚠ Как в Python: любая ошибка — «нет». Скрытое и отсутствующее отвечают одинаково.
    try:
        return bool(вопрос(sfs, путь))
    except TyphonError:
        raise
    except (OSError, ValueError):
        return False
    except Exception as e:
        if _предел_оболочки(e):
            return False
        raise


def _п_exists(serotonin, mod, args, kwargs):
    return _проверка_пути(serotonin, mod, args, kwargs, "exists", lambda s, p: s.exists(p))


def _п_isfile(serotonin, mod, args, kwargs):
    return _проверка_пути(serotonin, mod, args, kwargs, "isfile", lambda s, p: s.is_file(p))


def _п_isdir(serotonin, mod, args, kwargs):
    return _проверка_пути(serotonin, mod, args, kwargs, "isdir", lambda s, p: s.is_dir(p))


def _п_getsize(serotonin, mod, args, kwargs):
    (путь,) = _связать(serotonin, "getsize", [_ab.req("filename")], args, kwargs)
    _оплатить_путь(serotonin, путь, "getsize", "filename")
    mod._ctx.вылить_буферы(serotonin)
    sfs = mod._ctx.sfs
    размер = _через_оболочку(путь, lambda: sfs.size(путь), serotonin=serotonin)
    if isinstance(размер, bool) or not isinstance(размер, int) or размер < 0:
        raise TypeError("ядро вернуло размер не целым")
    return размер


def _строки_пути(serotonin, args, функция):
    """Аргументы строковых функций `os.path`: строки, оплата суммарной длины ДО работы."""
    for a in args:
        if not isinstance(a, str):
            raise _ошибка_типа("%s() argument must be str, not '%s'"
                               % (функция, _имя_типа_значения(a)))
    serotonin.stress(_ЦЕНА_СТРОКОВОЙ)
    for a in args:
        serotonin.stress_magnitude(len(a), _ПУТЬ_БИТ)
        serotonin.stress(len(a))


def _п_join(serotonin, mod, args, kwargs):
    if kwargs:
        raise _ошибка_типа("join() takes no keyword arguments")
    if not args:
        raise _ошибка_типа("join() missing required argument 'a'")
    serotonin.stress_magnitude(len(args), 14)
    _строки_пути(serotonin, args, "join")
    return mod._ctx._пути.join(*args)


def _одна_строка(serotonin, args, kwargs, функция):
    (путь,) = _связать(serotonin, функция, [_ab.req("p", kw_ok=False)], args, kwargs)
    _строки_пути(serotonin, (путь,), функция)
    return путь


def _п_basename(serotonin, mod, args, kwargs):
    return mod._ctx._пути.basename(_одна_строка(serotonin, args, kwargs, "basename"))


def _п_dirname(serotonin, mod, args, kwargs):
    return mod._ctx._пути.dirname(_одна_строка(serotonin, args, kwargs, "dirname"))


def _п_splitext(serotonin, mod, args, kwargs):
    return tuple(mod._ctx._пути.splitext(_одна_строка(serotonin, args, kwargs, "splitext")))


def _п_abspath(serotonin, mod, args, kwargs):
    path = _одна_строка(serotonin, args, kwargs, "abspath")
    result = _через_оболочку(path, lambda: mod._ctx.sfs.abspath(path or "."), serotonin=serotonin)
    serotonin.stress(len(result))
    return result


def _п_normpath(serotonin, mod, args, kwargs):
    return mod._ctx._пути.normpath(_одна_строка(serotonin, args, kwargs, "normpath"))


def _п_isabs(serotonin, mod, args, kwargs):
    return mod._ctx._пути.isabs(_одна_строка(serotonin, args, kwargs, "isabs"))


_ФУНКЦИИ_PATH = {
    "abspath": _п_abspath, "normpath": _п_normpath, "isabs": _п_isabs,
    "exists": _п_exists, "isfile": _п_isfile, "isdir": _п_isdir, "getsize": _п_getsize,
    "join": _п_join, "basename": _п_basename, "dirname": _п_dirname, "splitext": _п_splitext,
}
_ДОСТУПНО_PATH = ", ".join("os.path.%s" % и for и in sorted(_ФУНКЦИИ_PATH))


# ═══════════════════════════════ ПРОСТРАНСТВО МОДУЛЯ ФАСАДА ═══════════════════════════════

class FacadeNamespace:
    """`import PIL` — модуль фасада со списком точек входа (`python_modules={"PIL": [...]}`).

    Живёт здесь, рядом с `os`, потому что это то же семейство — модуль как значение — и
    проходит те же точки диспетчеризации: имя типа `module`, равенство тождеством, печать
    `<module 'PIL'>`, наружу не уезжает. Членов-функций нет; читаемые члены — точки входа,
    выданные прогону (`PIL.Image` — тот же объект, что получил бы `from PIL import Image`).
    """

    __slots__ = ("_имя", "_точки")

    def __init__(self, имя, точки):
        self._имя = имя
        self._точки = dict(точки)


# ═══════════════════════════════ ДИСПЕТЧЕРИЗАЦИЯ ═══════════════════════════════
#
# Ответы в той же форме, что у `DANGER_math` / `DANGER_regex`: `DANGER_methods.lookup` и
# `member_read_lookup` спрашивают модули одинаково и не знают про их устройство.

_ТИПЫ = (ScriptFile, OsModule, OsPathModule, FacadeNamespace)


def is_file_value(value):
    return isinstance(value, _ТИПЫ)


def type_name(value):
    """Имя для текстов ошибок (как у Python) и для `type()`. None — не наш тип."""
    if isinstance(value, ScriptFile):
        return value.имя_типа
    if isinstance(value, (OsModule, OsPathModule, FacadeNamespace)):
        return "module"
    return None


def lookup(value, name):
    """Метод/функция как обёртка bound(serotonin, args, kwargs), или None."""
    if isinstance(value, ScriptFile):
        impl = _МЕТОДЫ_ФАЙЛА.get(name)
        if impl is None:
            if name in _НЕТ_У_ФАЙЛА:
                raise _нет_здесь("%s.%s" % (value.имя_типа, name),
                                 ", ".join(sorted(_МЕТОДЫ_ФАЙЛА)) + ", name, mode, closed")
            return None
    elif isinstance(value, OsModule):
        impl = _ФУНКЦИИ_OS.get(name)
        if impl is None:
            if name in _OS_READ_NAMES:
                return None
            raise _нет_здесь("os.%s" % name, _ДОСТУПНО_OS)
    elif isinstance(value, OsPathModule):
        impl = _ФУНКЦИИ_PATH.get(name)
        if impl is None:
            raise _нет_здесь("os.path.%s" % name, _ДОСТУПНО_PATH)
    else:
        return None                                   # у пространства фасада функций нет
    return lambda serotonin, args, kwargs: impl(serotonin, value, args, kwargs)


_FILE_READ_NAMES = ("name", "mode", "closed")
_OS_READ_NAMES = ("path",)


def member_read_lookup(value, name):
    """Читаемый член как геттер (serotonin) -> значение, или None."""
    if isinstance(value, ScriptFile):
        if name not in _FILE_READ_NAMES:
            return None

        def член(serotonin):
            serotonin.stress(1)
            return _член_файла(value, name)
        return член
    if isinstance(value, OsModule):
        if name in _OS_READ_NAMES:
            def член_path(serotonin):
                serotonin.stress(1)
                return value._ctx.os_path
            return член_path
        if name in _ФУНКЦИИ_OS:
            return None                               # функция без вызова — отказ выше
        raise _нет_здесь("os.%s" % name, _ДОСТУПНО_OS)
    if isinstance(value, OsPathModule):
        if name in _ФУНКЦИИ_PATH:
            return None
        raise _нет_здесь("os.path.%s" % name, _ДОСТУПНО_PATH)
    if isinstance(value, FacadeNamespace):
        if name not in value._точки:
            raise TyphonError(ErrorKind.TYPE, "module %s has no attribute %s"
                              % (_путь_для_текста(value._имя), _путь_для_текста(name)), guest_type='AttributeError')
        точка = value._точки[name]

        def член_пространства(serotonin):
            serotonin.stress(1)
            return точка
        return член_пространства
    return None


def точки_пространства(serotonin, value):
    """Имена точек входа пространства фасада, или None; заряд до копии и сортировки."""
    serotonin.stress(1)
    if isinstance(value, FacadeNamespace):
        serotonin.stress(len(value._точки))
        for name in value._точки:
            serotonin.stress(1)
            serotonin.stress(len(name))
        from .DANGER_methods import _merge_sort
        return _merge_sort(serotonin, list(value._точки))
    return None


def полное_имя_члена(value, name):
    """`os.listdir` для текста «функция, не значение». None — не наш модуль."""
    if isinstance(value, OsModule):
        return "os.%s" % name
    if isinstance(value, OsPathModule):
        return "os.path.%s" % name
    return None


def render(value):
    if isinstance(value, ScriptFile):
        return value.render()
    if isinstance(value, OsModule):
        return "<module 'os'>"
    if isinstance(value, OsPathModule):
        return "<module 'os.path'>"
    if isinstance(value, FacadeNamespace):
        return "<module %s>" % _путь_для_текста(value._имя)
    return None


def iter_lines(serotonin, value):
    """Поток строк файла для `for`, или None — не файл."""
    if isinstance(value, ScriptFile):
        value._читаемый()
        return value.поток(serotonin)
    return None


def all_lines(serotonin, value):
    """Снимок строк файла (распаковка, `list(f)`), или None — не файл."""
    if isinstance(value, ScriptFile):
        value._читаемый()
        return value.строки(serotonin)
    return None


def закрываемый(value):
    """Признак для `with`: значение умеет закрываться. Одно место, без перечня по именам."""
    return isinstance(value, ScriptFile)


def закрыть(serotonin, value):
    """Выход из `with` для файла: тот же путь, что `f.close()` из скрипта."""
    return value.закрыть(serotonin)
