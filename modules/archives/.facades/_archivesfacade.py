# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""Фасад над archivelib 2.1.1: архивы и кодировки в обличье модулей Python. TyphonHeavy 0.11.

**Что это.** Склейка между TyphonHeavy и библиотекой `archivelib`. Алгоритмов здесь нет:
разбор, распаковка, сборка zip и кодировки — вызовы библиотеки. Фасад выбирает вызов,
переводит аргументы, держит живые объекты между вызовами и ведёт файлы через шлюз прогона.

**Под что маскируется.** Замер по четырём моделям (сентябрь) показал: модель мыслит
форматом — «это zip, беру zipfile». Универсальный вход (`shutil.unpack_archive`) не написала
ни одна. Поэтому точек входа столько, сколько модулей модель импортирует:

    zipfile  tarfile  rarfile  py7zr  gzip  bz2  lzma  base64  binascii

**Что сверх Python, и почему.** Архив агент в первую очередь ВСКРЫВАЕТ, причём чужой.
Отсюда три вещи, которых нет у образцов:

    extractall() безопасен без параметров у всех читателей; filter='fully_trusted'
                 защиту ВЫКЛЮЧАЕТ, а не включает
    extractall() возвращает отчёт: что легло, что отвергнуто, что битое
    check()      что опасно — до распаковки

**Файлы.** Библиотека ходит в файловую систему только через дверь хоста
(`archivelib.set_host`). Дверь одна на процесс, а шлюз у каждого прогона свой, поэтому
дверь здесь — диспетчер: на время каждого вызова библиотеки фасад кладёт свою среду в
`contextvars`, и дверь берёт шлюз оттуда. Вне вызова дверь отказывает — к `os` она не
откатывается никогда.

**Пишет либа, и только она**: zip, tar (.gz/.bz2/.xz) и одиночные gz/bz2/xz — писателями
`archivelib.create`. Своего сжатия (gzip/bz2/lzma стандартной библиотеки) в фасаде больше нет.

**`with` и ошибки (TyphonHeavy 0.11).** Архивы и сжатые файлы закрываются `close()` или
блоком `with` (`@typhon_release`); что не закрыто, закрывает механика в конце прогона, и
записываемый zip при этом дописывается. `try` в языке нет — поэтому есть проверки заранее:
`is_zipfile`, `is_tarfile`, `is_rarfile`, `is_7zfile`.

**Как в Python.** Точки входа — модули (`TYPHON_MODULE`), типы отдаются экспортами и
создаются вызовом: `zipfile.ZipFile(...)`, `zipfile.ZipInfo(...)`, `tarfile.TarInfo(...)`,
`rarfile.RarFile(...)`, `py7zr.SevenZipFile(...)`. Код открытия живёт в модулях (`_ZipFile`
и соседи), конструктор типа «усыновляет» собранный им объект. Файл, открытый скриптом в
'rb', читается сразу целиком; запись архива в открытый файл — отказ с рецептом (`getvalue()`).
"""

import contextlib
import contextvars
import datetime as _dt
import posixpath

_ИМЕНА_КИТА = ("Facade", "FacadeRefusal", "Group", "typhon_release", "typhon_type",
               "typhon_visible", "typhon_constructor", "typhon_iter", "typhon_exclude",
               "is_script_file", "script_file_read", "ScriptFileToken")
try:
    from typhon_heavy import facade_kit as _кит
except ImportError:                                            # голый Python
    import facade_kit as _кит
(Facade, FacadeRefusal, Group, typhon_release, typhon_type, typhon_visible, typhon_constructor,
 typhon_iter, typhon_exclude, is_script_file, script_file_read, ScriptFileToken) = (
    getattr(_кит, _и) for _и in _ИМЕНА_КИТА)

import archivelib


# ═════════════════════════ пороги по методу §10 канона ═════════════════════════
#
# Метод: чем эта штука бывает в жизни → тяжёлый-но-честный случай → ×10 → там кусается.

# Объём архива. В жизни: дистрибутив 5–50 МБ, дамп 100–500 МБ. Тяжёлое-но-честное: образ
# на 2 ГБ. ×10 — 20 ГБ, это 35 бит.
БИТ_АРХИВА = 35

# Число членов. Тяжёлое-но-честное: node_modules на 300 000 файлов. ×10 — 3 млн, 22 бита.
БИТ_ЧЛЕНОВ = 22

# Размер одного члена. Тяжёлое-но-честное: видео на 4 ГБ. ×10 — 40 ГБ, 36 бит.
БИТ_ЧЛЕНА = 36

# Длина имени или пути. Тяжёлое-но-честное: путь на 4096. ×10 — 40 960, 16 бит.
#
# ⚠ Порог низкий НАМЕРЕННО: длинное имя — не полезная нагрузка, а приём. Переполнением
# PATH_MAX обходили `filter="data"` в CVE-2025-4517.
БИТ_ИМЕНИ = 16

# Число томов многотомного RAR. В жизни: десятки. ×10 — тысячи, 12 бит.
БИТ_ТОМОВ = 12

# Значения filter= — словарь из Python 3.12, tarfile.
ФИЛЬТРЫ = ("data", "tar", "fully_trusted")

# Константы сжатия zipfile — числа те же, что в Python.
ZIP_STORED = 0
ZIP_DEFLATED = 8
ZIP_BZIP2 = 12
ZIP_LZMA = 14
МЕТОД_ЗАПИСИ = {ZIP_STORED: "store", ZIP_DEFLATED: "deflate"}
# Метод члена у либы (Entry.method) → номер zipfile. У rar и 7z номеров zipfile нет: None.
НОМЕР_МЕТОДА = {"store": 0, "deflate": 8, "deflate64": 9, "bzip2": 12, "lzma": 14,
                "zstd": 93, "xz": 95, "ppmd": 98}

# Сколько томов RAR искать рядом с первым, если их не перечислили.
ПРЕДЕЛ_ТОМОВ = 999


# ═════════════════════════ отказы, доходящие до скрипта ═════════════════════════

def _не_то(текст):
    """Отказ, который ДОЙДЁТ до скрипта.

    ⚠ Обёртка вызовов пропускает наружу только `FacadeRefusal`; питоновское исключение из
    фасада заменяется безликим отказом. Поэтому всякая проверка поднимает `FacadeRefusal`.
    """
    raise FacadeRefusal("value", текст)


def _не_тот_тип(текст):
    raise FacadeRefusal("type", текст)


# ═════════════════════════ мост организма ═════════════════════════

class _Мост:
    """Организм TyphonHeavy в виде `Creature`, которого ждёт archivelib.

    Контракт организма фасада — четыре метода: `stress`, `stress_magnitude`, `charge`,
    `release`. Библиотека зовёт шесть: добавляются `stress_field` и вложенность
    (`descend`/`ascend`). Мост добавляет недостающее и тратит в ОБЩИЙ кошелёк напрямую.

    ⚠ Показаний организма (`cortisol_peak`, `serotonin`) мост не даёт: их нет в контракте.
    Прежний мост читал `организм.cortisol.peak` — внутренность, которой у другого слушателя
    может не быть.

    Вложенность — как у самой библиотеки: ниже пола (24 уровня) бесплатно, глубже каждый
    уровень дорожает в 1,11 раза. Числа взяты из `archivelib.Limits` по умолчанию, чтобы
    вложенный архив стоил здесь столько же, сколько под собственным организмом либы.
    """

    ПОЛ = 24
    ЧИСЛ = 111
    ЗНАМ = 100
    ПОТОЛОК = 1 << 20
    ШКАЛА = 1 << 10

    def __init__(self, организм):
        self._общий = организм
        self._штрафы = [self.ШКАЛА]
        self._живая = 0

    def stress(self, n=1, op=None):
        штраф = self._штрафы[-1]
        цена = (n * штраф) // self.ШКАЛА
        if цена < n:
            цена = n
        if цена < 1:
            цена = 1
        self._общий.stress(цена)

    def stress_field(self, raw_len, op=None):
        """Заплатить за ДЛИНУ поля до разбора: имя на миллион байт отлетает по цене длины."""
        self.stress(raw_len)

    def descend(self, op=None):
        self.stress(2)
        глубина = len(self._штрафы) - 1
        if глубина >= self.ПОЛ:
            следующий = (self._штрафы[-1] * self.ЧИСЛ) // self.ЗНАМ
            if следующий > self.ПОТОЛОК:
                следующий = self.ПОТОЛОК
            if следующий < self._штрафы[-1]:
                следующий = self._штрафы[-1]
            self._штрафы.append(следующий)
        else:
            self._штрафы.append(self._штрафы[-1])

    def ascend(self, op=None):
        if len(self._штрафы) > 1:
            self._штрафы.pop()

    @property
    def depth(self):
        return len(self._штрафы) - 1

    def charge(self, n, op=None):
        self._общий.charge(n)
        self._живая += n

    def release(self, n, op=None):
        """Отпустить не больше, чем занял сам: в общем кошельке лежит память всего скрипта."""
        сколько = min(n, self._живая)
        if сколько:
            self._общий.release(сколько)
            self._живая -= сколько

    def отпустить_всё(self):
        """Вернуть всё, что библиотека заняла через этот мост и не отпустила сама.

        ⚠ Зовётся, когда объект библиотеки закрыт или разовый вызов окончен: дальше этой
        памятью никто не владеет. Найдено проверкой парности: чтение члена 7z и разжатие
        одиночного gzip/bz2/xz оставляли заряженным размер выхода (записка автору либы).
        Без этого каждый такой вызов поднимал общий кортизол скрипта навсегда.
        """
        if self._живая:
            self._общий.release(self._живая)
            self._живая = 0


def _организм(milieu):
    return _Мост(milieu.organism)


# ═════════════════════════ дверь хоста над шлюзом прогона ═════════════════════════

_СРЕДА = contextvars.ContextVar("archivefacade_milieu", default=None)


class _ДверьШлюза:
    """Дверь хоста archivelib поверх `milieu.sfs` текущего прогона.

    ⚠ **Дверь одна на процесс, шлюз — у каждого прогона свой.** Поэтому дверь не помнит
    шлюз, а берёт его на каждом обращении из `contextvars`: фасад кладёт туда свою среду на
    время вызова библиотеки (`_у_библиотеки`). `ContextVar` своя у каждого потока, так что
    параллельные прогоны в одном процессе друг друга не видят.

    ⚠ **Вне вызова фасада дверь отказывает.** Откатиться к `DefaultHost` на `os` значило бы
    открыть файловую систему машины мимо правил — ровно то, от чего шлюз защищает.

    Пути передаются шлюзу как есть: нормализует и проверяет их он.
    """

    def _шлюз(self):
        среда = _СРЕДА.get()
        if среда is None:
            raise PermissionError("file access is restricted here")
        return среда.sfs

    def open_read(self, path):
        return _ЧтениеШлюза(self._шлюз().open(path, "rb"), _СРЕДА.get().organism)

    def open_write(self, path):
        return self._шлюз().open(path, "wb")

    def make_dirs(self, path):
        self._шлюз().makedirs(path, exist_ok=True)

    def real_path(self, path):
        """Канонический путь — ЛЕКСИЧЕСКИ.

        ⚠ `sfs.realpath` проходит путь от корня и спотыкается о предков за правилами
        (`/tmp` при правиле на `/tmp/…/файлы`): «нет такого файла» на любой распаковке.
        Либе этот метод нужен для одной проверки — «член не вышел из каталога», — и
        лексической нормализации для неё хватает: ссылок archivelib не создаёт никогда, а
        каждую запись всё равно проверяет шлюз по правилам прогона.
        """
        self._шлюз()
        return posixpath.normpath(path)

    def replace(self, src, dst):
        шлюз = self._шлюз()
        if шлюз.exists(dst) and not шлюз.is_dir(dst):
            шлюз.remove(dst)
        шлюз.rename(src, dst)

    def remove(self, path):
        шлюз = self._шлюз()
        if шлюз.lexists(path):
            шлюз.remove(path)

    def is_dir(self, path):
        return self._шлюз().is_dir(path)

    def list_dir(self, path):
        return _список_шлюза(_СРЕДА.get(), path)


class _ЧтениеШлюза:
    """Файл шлюза для либы — с отпуском заряда чтения.

    ⚠ Договор шлюза: каждое `read()` ЗАРЯЖАЕТ организм на отданные байты, а отпускает тот,
    кто их держит. Байты дальше держит либа и платит за них своим организмом — через мост,
    в тот же кошелёк. Без отпуска здесь каждый прочитанный байт архива висел бы в кортизоле
    прогона до его конца: найдено замером на настоящем шлюзе (проверка памяти раньше шла на
    заглушке, которая чтение не заряжала).
    """

    def __init__(self, файл, организм):
        self._ф = файл
        self._о = организм

    def read(self, *арг):
        данные = self._ф.read(*арг)
        if данные:
            self._о.release(len(данные))
        return данные

    def readinto(self, буфер):
        данные = self.read(len(буфер))
        буфер[:len(данные)] = данные
        return len(данные)

    def __getattr__(self, имя):
        return getattr(self._ф, имя)


def _список_шлюза(milieu, путь):
    """Имена в папке через шлюз; заряд за список отпускается сразу — имена дальше держит
    вызывающий как обычные строки.

    ⚠ Шлюз заряжает список по своей формуле (`_names_bytes` в milieu_fs: 4 байта на знак и
    56 на имя, плюс 64 на список), а вызова «отпусти список» у него нет. Формула повторена
    здесь; если шлюз её поменяет, проверка памяти на настоящем шлюзе это покажет. Просьба
    автору TyphonHeavy — отпуск по самому списку (записка).
    """
    имена = list(milieu.sfs.listdir(путь))
    milieu.organism.release(sum(len(и) * 4 + 56 for и in имена) + 64)
    return имена


def _прочитать_через_шлюз(milieu, путь):
    """Байты файла через шлюз; заряд чтения отпускается сразу — дальше байты держит тот, кто
    их берёт, и заряжает их сам (`_заряжено_записью` писателя)."""
    данные = bytes(milieu.sfs.read_bytes(путь))
    milieu.organism.release(len(данные))
    return данные


archivelib.set_host(_ДверьШлюза())


def _имя_пути(путь):
    return путь if isinstance(путь, str) else "<bytes>"


@contextlib.contextmanager
def _у_библиотеки(milieu, что=None):
    """Вызов библиотеки: среда — двери, исключения — в отказы на языке Python.

    ⚠ Ловятся ТОЛЬКО исключения библиотеки и файловой системы. Исчерпание организма
    TyphonHeavy летит сквозь мост своим типом и должно дойти до интерпретатора нетронутым:
    перехвати его здесь — и прогон, у которого кончился запас, продолжил бы работу.
    """
    метка = _СРЕДА.set(milieu)
    try:
        yield
    except archivelib.MemberNotFound as e:
        _не_то("There is no item named %r in the archive" % (_имя_из(e, что),))
    except archivelib.BadPassword:
        _не_то("Bad password for file %r" % (что or "the archive",))
    except archivelib.PasswordRequired:
        _не_то("File %r is encrypted, password required for extraction: setpassword(pwd) "
               "or read(name, pwd=...) for zip and rar, password= when opening a 7z"
               % (что or "the archive",))
    except archivelib.UnsupportedFeature as e:
        _не_то("That compression method is not supported: %s" % e)
    except archivelib.DecodeError as e:
        _не_то("Incorrect padding or invalid character: %s" % e)
    except archivelib.UnsafeMember as e:
        _не_то("refusing an unsafe member: %s" % e)
    except archivelib.CorruptArchive as e:
        _не_то("the archive is damaged: %s" % e)
    except archivelib.VegetativePanic:
        # Сюда попадает только паника СОБСТВЕННОГО организма либы — с мостом её быть не
        # должно. Если она есть, текст про устройство скрипту не нужен.
        _не_то("the archive needs more work or memory than this run allows")
    except archivelib.ArchiveError as e:
        _не_то("the archive could not be read: %s" % e)
    except FileNotFoundError:
        _не_то("[Errno 2] No such file or directory: %r" % (что or "",))
    except IsADirectoryError:
        _не_то("[Errno 21] Is a directory: %r" % (что or "",))
    except PermissionError:
        _не_то("[Errno 13] Permission denied: %r" % (что or "",))
    except OSError:
        _не_то("the file %r could not be read or written" % (что or "",))
    finally:
        _СРЕДА.reset(метка)


def _имя_из(исключение, запасное):
    for арг in getattr(исключение, "args", ()):
        if isinstance(арг, str) and арг:
            return арг
    return запасное or ""


# ═════════════════════════ перевод аргументов ═════════════════════════

def _целое(значение, что):
    if isinstance(значение, bool) or not isinstance(значение, (int, float)):
        _не_тот_тип("%s must be a number" % что)
    return int(значение)


def _строка(значение, что):
    if not isinstance(значение, str):
        _не_тот_тип("%s must be a string" % что)
    return значение


def _байты_или_строка(значение, что):
    """Данные для записи: байты как есть, строка — в UTF-8, как `writestr` у zipfile."""
    if isinstance(значение, (bytes, bytearray)):
        return bytes(значение)
    if isinstance(значение, str):
        return значение.encode("utf-8")
    _не_тот_тип("%s must be bytes or a string" % что)


def _байты(значение, что):
    if not isinstance(значение, (bytes, bytearray)):
        _не_тот_тип("%s must be bytes" % что)
    return bytes(значение)


def _пароль(значение):
    """Пароль строкой или байтами.

    ⚠ `zipfile` требует байты, `py7zr` — строку, и модели путают в обе стороны. Принимаем оба,
    иначе половина попыток отлетит на типе.
    """
    if значение is None:
        return None
    if isinstance(значение, (bytes, bytearray)):
        return bytes(значение).decode("utf-8", "surrogateescape")
    if isinstance(значение, str):
        return значение
    _не_тот_тип("the password must be a string or bytes")


def _фильтр(значение):
    if значение is None:
        return "data"
    if значение not in ФИЛЬТРЫ:
        _не_то("filter must be 'data' (safe, the default), 'tar' (allows links inside the "
               "destination) or 'fully_trusted' (no checks at all)")
    return значение


def _политика(режим):
    """Значение `filter=` → политика библиотеки. Умолчание — самое строгое.

    ⚠ Словарь взят из `tarfile` (Python 3.12): там это штатное имя, и модели, что его знают,
    попадут.
    """
    if режим == "fully_trusted":
        return archivelib.ExtractionPolicy(
            allow_symlinks=True, allow_hardlinks=True, allow_special=True,
            allow_setuid=True, reject_unicode_collisions=False)
    if режим == "tar":
        return archivelib.ExtractionPolicy(allow_symlinks=True, allow_hardlinks=True)
    return archivelib.ExtractionPolicy()


def _источник(milieu, file, что):
    """`file` образца → то, что понимает `archivelib.open`: путь или байты.

    У настоящего модуля это путь или файловый объект. Модуля `io` в языке нет, поэтому
    байты принимаются напрямую — так же, как `Image.open(data)` в фасаде Pillow.
    """
    organism = milieu.organism
    if isinstance(file, str):
        organism.stress_magnitude(len(file), БИТ_ИМЕНИ)
        organism.stress(len(file))
        return file
    if isinstance(file, (bytes, bytearray)):
        organism.stress_magnitude(len(file), БИТ_АРХИВА)
        return bytes(file)
    if is_script_file(file):
        return _прочитать_открытый(milieu, file)
    _не_тот_тип("%s takes a file name, a file opened with 'rb' or the bytes of the archive"
                % что)


def _прочитать_открытый(milieu, fp):
    """Файл, открытый скриптом в 'rb': целиком, сразу, кусками — жетон живёт только во время
    вызова. Заряд чтения отпускается: дальше байты держит библиотека и платит за них сама."""
    куски = []
    всего = 0
    while True:
        кусок = script_file_read(fp, 1 << 20)
        if not кусок:
            break
        куски.append(кусок)
        всего += len(кусок)
        milieu.organism.stress_magnitude(всего, БИТ_АРХИВА)
    if isinstance(fp, ScriptFileToken):
        milieu.organism.release(всего)
    return b"".join(куски)


# Мост каждого открытого объекта библиотеки — чтобы при закрытии отпустить оставленное.
_МОСТЫ = {}


def _открыть(milieu, источник, пароль=None, тома=None):
    мост = _организм(milieu)
    with _у_библиотеки(milieu, _имя_пути(источник)):
        архив = archivelib.open(источник, password=пароль, volumes=тома, creature=мост)
    _МОСТЫ[id(архив)] = мост
    return архив


def _закрыть_архив(milieu, архив):
    """Закрыть объект библиотеки и отпустить всё, что осталось на его мосте."""
    try:
        with _у_библиотеки(milieu):
            архив.close()
    finally:
        мост = _МОСТЫ.pop(id(архив), None)
        if мост is not None:
            мост.отпустить_всё()


def _вид(архив):
    имя = type(архив).__name__
    карта = {"ZipArchive": "zip", "TarArchive": "tar", "SevenZipArchive": "7z",
             "Rar3Archive": "rar", "Rar5Archive": "rar", "RarArchive": "rar",
             "ArArchive": "ar", "CpioArchive": "cpio", "SingleFileArchive": "compressed"}
    for ключ, вид in карта.items():
        if имя.startswith(ключ.replace("Archive", "")):
            return вид
    return имя.replace("Archive", "").lower()


def _опознать(milieu, file, ждём):
    """`is_zipfile` и соседи: открыть и посмотреть вид. Никогда не отказывает на данных."""
    milieu.organism.stress(1)
    if not isinstance(file, (str, bytes, bytearray)) and not is_script_file(file):
        return False
    источник = _источник(milieu, file, "this check")
    мост = _организм(milieu)
    метка = _СРЕДА.set(milieu)
    try:
        архив = archivelib.open(источник, creature=мост)
    except (archivelib.ArchiveError, OSError):
        мост.отпустить_всё()
        return False
    finally:
        _СРЕДА.reset(метка)
    try:
        return _вид(архив) in ждём
    finally:
        метка = _СРЕДА.set(milieu)
        try:
            архив.close()
        except (archivelib.ArchiveError, OSError):
            pass
        finally:
            _СРЕДА.reset(метка)
            мост.отпустить_всё()


def _со_слэшем(запись):
    """Имя члена, как его показывает zipfile: каталог — с `/` на конце."""
    имя = запись.name or ""
    if запись.is_dir and not имя.endswith("/"):
        return имя + "/"
    return имя


def _дата(mtime):
    """Время члена → кортеж `date_time`, как у `ZipInfo`. По UTC: прогон детерминирован.
    Чистая арифметика от эпохи: часов не читает, модуля time не трогает."""
    начало = _dt.datetime(1970, 1, 1)
    try:
        t = начало + _dt.timedelta(seconds=int(mtime or 0))
    except (OverflowError, ValueError, TypeError):
        t = начало
    if t.year < 1980:
        return (1980, 1, 1, 0, 0, 0)
    return (t.year, t.month, t.day, t.hour, t.minute, t.second)


def _секунды(date_time):
    """`date_time` zipfile (год, месяц, день, час, минута, секунда) → секунды unix, UTC.
    Чистая арифметика: так либа и пишет DOS-время — без пояса."""
    if not isinstance(date_time, (tuple, list)) or len(date_time) < 6:
        _не_тот_тип("date_time must be (year, month, day, hour, minute, second)")
    части = [_целое(ч, "date_time") for ч in date_time[:6]]
    if части[0] < 1980:
        _не_то("ZIP does not support timestamps before 1980")
    try:
        момент = _dt.datetime(*части)
    except ValueError:
        _не_то("date_time is not a real date")
    return int((момент - _dt.datetime(1970, 1, 1)).total_seconds())


# ═════════════════════════ член архива ═════════════════════════

class _Член:
    """Общее тело ZipInfo и TarInfo: обёртка над `archivelib.Entry` — или своё описание
    члена, который скрипт собирается ЗАПИСАТЬ (`zipfile.ZipInfo(...)`,
    `tarfile.TarInfo(...)`): тогда `_запись` пуста, а поля лежат в `_своё`."""

    def _з(self):
        return self._запись

    def _имя(self):
        self.milieu.organism.stress(1)
        if self._запись is None:
            return self._своё["name"]
        return self._запись.name

    def _размер(self):
        self.milieu.organism.stress(1)
        if self._запись is None:
            return int(self._своё.get("size", 0))
        return int(self._запись.size_hint or 0)

    def _поле(self, имя):
        """Поле записи либы, или None у своего описания."""
        self.milieu.organism.stress(1)
        if self._запись is None:
            return None
        return getattr(self._запись, имя, None)

    def _своё_ли(self, что):
        if self._запись is None:
            return self._своё
        _не_то("%s of a member read from an archive cannot be changed" % что)


@typhon_type
class ZipInfo(_Член):
    """Член zip, rar или 7z — как `zipfile.ZipInfo`."""

    TYPHON_QUALNAME = "zipfile.ZipInfo"
    TYPHON_DESCRIPTION = (
        ("One member of a zip, rar or 7z: filename, file_size, compress_size, "
        "compress_type, CRC, date_time, flag_bits, is_dir(). zipfile.ZipInfo(name, "
        "date_time) makes one to pass to writestr."))

    def __init__(self, milieu, запись=None, слэш=True, своё=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._запись = запись
        self._слэш = слэш
        self._своё = своё

    @typhon_constructor
    def _создать(self, filename: str = "NoName",
                 date_time: tuple = (1980, 1, 1, 0, 0, 0)) -> None:
        готовый = ZipfileModule(self.milieu)._ZipInfo(filename, date_time)
        self._запись, self._своё = готовый._запись, готовый._своё

    @typhon_visible(
        "The member's name inside the archive; a directory ends with '/'.")
    @property
    def filename(self) -> str:
        имя = self._имя()
        if self._запись is None:
            return имя
        return _со_слэшем(self._запись) if self._слэш else имя

    @typhon_visible("Size once unpacked, in bytes.")
    @property
    def file_size(self) -> int:
        return self._размер()

    @typhon_visible(
        "When it was last changed, as (year, month, day, hour, minute, second).")
    @property
    def date_time(self) -> tuple:
        self.milieu.organism.stress(1)
        if self._запись is None:
            return tuple(self._своё["date_time"])
        return _дата(self._запись.mtime)

    @date_time.setter
    def date_time(self, значение):
        self.milieu.organism.stress(1)
        своё = self._своё_ли("date_time")
        _секунды(значение)
        своё["date_time"] = tuple(int(ч) for ч in значение[:6])

    @typhon_visible(
        ("Size inside the archive (compressed), in bytes; None when the archive does not "
        "record it — a member of a solid 7z block or inside a .tar.gz."))
    @property
    def compress_size(self) -> int | None:
        размер = self._поле("packed_size")
        return None if размер is None else int(размер)

    @typhon_visible(
        ("Compression as a zipfile number: ZIP_STORED 0, ZIP_DEFLATED 8, ZIP_BZIP2 12, "
        "ZIP_LZMA 14 (also 9 deflate64, 93 zstd, 95 xz, 98 ppmd). None for rar and 7z "
        "methods — see method."))
    @property
    def compress_type(self) -> int | None:
        if self._запись is None:
            self.milieu.organism.stress(1)
            return self._своё.get("compress_type")
        метод = self._поле("method")
        if метод is None and self._запись.is_dir:
            return ZIP_STORED            # каталог: у zipfile — 0, данных нет
        return НОМЕР_МЕТОДА.get(метод)

    @compress_type.setter
    def compress_type(self, значение):
        self.milieu.organism.stress(1)
        своё = self._своё_ли("compress_type")
        _метод_записи(значение)
        своё["compress_type"] = _целое(значение, "compress_type")

    @typhon_visible(
        ("CRC-32 of the unpacked data from the header; None where the archive keeps none "
        "(AE-2 zip, RAR5 with a key, a .tar.gz member)."))
    @property
    def CRC(self) -> int | None:
        crc = self._поле("crc32")
        if crc is None and self._запись is not None and self._запись.is_dir:
            return 0                     # каталог: у zipfile CRC пустых данных — 0
        return None if crc is None else int(crc)

    @typhon_visible("Flag bits: bit 0 (value 1) set means encrypted.")
    @property
    def flag_bits(self) -> int:
        return 1 if self._поле("encrypted") else 0

    @typhon_visible(
        "Whether this member's data is encrypted, as RarInfo.needs_password().")
    def needs_password(self) -> bool:
        return bool(self._поле("encrypted"))

    @typhon_visible(
        ("members,+::The compression method as the archive records it: 'store', 'deflate', "
        "'lzma', 'bzip2' in zip; a chain such as 'bcj+lzma2' or 'ppmd' in 7z; 'rar3', "
        "'rar5' or 'rar7' in rar. None for directories and links."))
    @property
    def method(self) -> str | None:
        return self._поле("method")

    @typhon_visible("Whether this member is a directory.")
    def is_dir(self) -> bool:
        self.milieu.organism.stress(1)
        if self._запись is None:
            return self._своё["name"].endswith("/")
        return bool(self._запись.is_dir)

    @typhon_visible(
        ("members,+::What sort of member this is: 'file', 'dir', 'symlink', 'hardlink', "
        "'fifo', 'socket' or 'device'."))
    @property
    def kind(self) -> str:
        self.milieu.organism.stress(1)
        if self._запись is None:
            return "dir" if self._своё["name"].endswith("/") else "file"
        return self._запись.kind

    @typhon_visible(
        "members,+::Where this link points, or '' when it is not a link.")
    @property
    def link_target(self) -> str:
        return self._поле("link_target") or ""

    @typhon_visible(
        ("members,+::Whether this link points outside the archive or at an absolute path — "
        "unpacking such a link lets the archive write wherever it points."))
    @property
    def link_suspicious(self) -> bool:
        return bool(self._поле("link_suspicious"))


@typhon_type
class TarInfo(_Член):
    """Член tar, cpio или ar — как `tarfile.TarInfo`."""

    TYPHON_QUALNAME = "tarfile.TarInfo"
    TYPHON_DESCRIPTION = (
        ("One member of a tar: name, size, mtime, isfile(), isdir(), issym(), linkname. "
        "tarfile.TarInfo(name) makes one to pass to addfile; set its size (and mtime) "
        "first."))

    def __init__(self, milieu, запись=None, своё=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._запись = запись
        self._своё = своё

    @typhon_constructor
    def _создать(self, name: str = "") -> None:
        готовый = TarfileModule(self.milieu)._TarInfo(name)
        self._запись, self._своё = готовый._запись, готовый._своё

    @typhon_visible("The member's path inside the archive.")
    @property
    def name(self) -> str:
        return self._имя()

    @name.setter
    def name(self, значение):
        self.milieu.organism.stress(1)
        self._своё_ли("name")["name"] = _строка(значение, "name")

    @typhon_visible("Size in bytes.")
    @property
    def size(self) -> int:
        return self._размер()

    @size.setter
    def size(self, значение):
        self.milieu.organism.stress(1)
        размер = _целое(значение, "size")
        if размер < 0:
            _не_то("size must not be negative")
        self.milieu.organism.stress_magnitude(размер, БИТ_ЧЛЕНА)
        self._своё_ли("size")["size"] = размер

    @typhon_visible("When it was last changed, as a unix timestamp.")
    @property
    def mtime(self) -> int:
        self.milieu.organism.stress(1)
        if self._запись is None:
            return int(self._своё.get("mtime", 0))
        return int(self._запись.mtime or 0)

    @mtime.setter
    def mtime(self, значение):
        self.milieu.organism.stress(1)
        self._своё_ли("mtime")["mtime"] = _целое(значение, "mtime")

    @typhon_visible("Where a link points, or ''.")
    @property
    def linkname(self) -> str:
        return self._поле("link_target") or ""

    @typhon_visible("Whether this is a regular file.")
    def isfile(self) -> bool:
        if self._запись is None:
            self.milieu.organism.stress(1)
            return not self._своё["name"].endswith("/")
        return self._поле("kind") == "file"

    @typhon_visible("Whether this is a directory.")
    def isdir(self) -> bool:
        if self._запись is None:
            self.milieu.organism.stress(1)
            return self._своё["name"].endswith("/")
        return bool(self._поле("is_dir"))

    @typhon_visible("Whether this is a symbolic link.")
    def issym(self) -> bool:
        return self._поле("kind") == "symlink"

    @typhon_visible("Whether this is a hard link.")
    def islnk(self) -> bool:
        return self._поле("kind") == "hardlink"

    @typhon_visible(
        "members,+::Whether this link points outside the archive or at an absolute path.")
    @property
    def link_suspicious(self) -> bool:
        return bool(self._поле("link_suspicious"))


# ═════════════════════════ открытый член ═════════════════════════

@typhon_type
class ExtFile:
    """Член, открытый как поток: `ZipFile.open(name)`, `TarFile.extractfile(member)`."""

    TYPHON_DESCRIPTION = (
        ("A member opened for reading, by ZipFile.open() or TarFile.extractfile(): read() "
        "for all of it, read(n) for the next n bytes. Call close() when done."))

    def __init__(self, milieu, поток=None, родитель=None, имя=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._поток = поток
        self._куски = None
        self._хвост = b""
        # Откуда член: архив-родитель и имя. Нужны, чтобы открыть член КАК АРХИВ под тем же
        # организмом — , матрёшка (open_nested).
        self._родитель = родитель
        self._имя = имя

    def _живой(self):
        if self._поток is None:
            _не_то("I/O operation on closed file.")
        return self._поток

    @typhon_visible(
        "Read the rest of the member, or at most size bytes; b'' when nothing is left.")
    def read(self, size: int = -1) -> bytes:
        self.milieu.organism.stress(1)
        поток = self._живой()
        сколько = _целое(size, "size")
        if сколько < 0 and self._куски is None:
            with _у_библиотеки(self.milieu):
                return bytes(поток.read())
        if сколько < 0:
            части = [self._хвост]
            self._хвост = b""
            with _у_библиотеки(self.milieu):
                for кусок in self._куски:
                    self.milieu.organism.stress(1)
                    части.append(bytes(кусок))
            return b"".join(части)
        self.milieu.organism.stress_magnitude(сколько, БИТ_ЧЛЕНА)
        if self._куски is None:
            with _у_библиотеки(self.milieu):
                self._куски = поток.chunks(max(сколько, 65536))
        while len(self._хвост) < сколько:
            self.milieu.organism.stress(1)
            with _у_библиотеки(self.milieu):
                кусок = next(self._куски, None)
            if кусок is None:
                break
            self._хвост += bytes(кусок)
        вышло = self._хвост[:сколько]
        self._хвост = self._хвост[сколько:]
        return вышло

    @typhon_visible("Close the member.")
    @typhon_release
    def close(self) -> None:
        self.milieu.organism.stress(1)
        поток = self._поток
        self._поток = None
        self._куски = None
        self._хвост = b""
        if поток is not None:
            with _у_библиотеки(self.milieu):
                поток.close()


# ═════════════════════════ отчёты ═════════════════════════

@typhon_type
class ExtractResult:
    """Чем кончилась распаковка. У образцов `extractall` возвращает None."""

    TYPHON_DESCRIPTION = (
        ("What came of unpacking: which members were written, which were refused as unsafe "
        "and which were damaged."))

    def __init__(self, milieu, отчёт=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._о = отчёт

    @typhon_visible("Whether everything went in with nothing refused or damaged.")
    @property
    def clean(self) -> bool:
        self.milieu.organism.stress(1)
        return bool(self._о.clean)

    @typhon_visible("Names of the members that were written.")
    def extracted(self) -> list:
        self.milieu.organism.stress(1)
        имена = list(self._о.extracted or ())
        self.milieu.organism.stress(len(имена))
        return имена

    @typhon_visible(
        "Names of the members refused as unsafe — they would have landed outside the "
        "destination, or were special files, or links pointing away.")
    def unsafe(self) -> list:
        self.milieu.organism.stress(1)
        имена = [п[0] if isinstance(п, tuple) else п for п in (self._о.unsafe or ())]
        self.milieu.organism.stress(len(имена))
        return имена

    @typhon_visible("members::Names of the members that turned out to be damaged.")
    def broken(self) -> list:
        self.milieu.organism.stress(1)
        имена = list(self._о.broken or ())
        self.milieu.organism.stress(len(имена))
        return имена

    @typhon_visible("members::Names of the members skipped for other reasons.")
    def skipped(self) -> list:
        self.milieu.organism.stress(1)
        имена = list(self._о.skipped or ())
        self.milieu.organism.stress(len(имена))
        return имена

    @typhon_visible("How many members were written.")
    @property
    def count(self) -> int:
        self.milieu.organism.stress(1)
        return len(self._о.extracted or ())


@typhon_type
class SafetyReport:
    """Что опасно — ДО извлечения. Такого нет ни у одного из образцов."""

    TYPHON_DESCRIPTION = (
        "What is dangerous in an archive, worked out before anything is unpacked.")

    def __init__(self, milieu, опасные=None, столкновения=None, всего=0, членов=0):
        self.milieu = milieu
        self._typhon_handle = None
        self._опасные = опасные or []
        self._столкновения = столкновения or []
        self._всего = всего
        self._членов = членов

    @typhon_visible(
        "Whether everything is safe to unpack. False means at least one member would land "
        "outside the destination, is a special file, or is a link pointing away.")
    @property
    def safe(self) -> bool:
        self.milieu.organism.stress(1)
        return not self._опасные

    @typhon_visible("Names of the members that are not safe to unpack.")
    def unsafe_names(self) -> list:
        self.milieu.organism.stress(1)
        self.milieu.organism.stress(len(self._опасные))
        return [и for и, _ in self._опасные]

    @typhon_visible(
        "Why each one is unsafe, in the order of unsafe_names: 'outside destination', "
        "'absolute path', 'special file', 'suspicious link' or 'unsafe name'.")
    def reasons(self) -> list:
        self.milieu.organism.stress(1)
        self.milieu.organism.stress(len(self._опасные))
        return [п for _, п in self._опасные]

    @typhon_visible(
        "members::Names that collide once letter case and Unicode form are taken into "
        "account — two members that would land on the same file.")
    def collisions(self) -> list:
        self.milieu.organism.stress(1)
        self.milieu.organism.stress(len(self._столкновения))
        return list(self._столкновения)

    @typhon_visible(
        "How many bytes all members add up to once unpacked, as far as the archive says. A "
        "small archive claiming an enormous total is a decompression bomb. Zero means the "
        "archive does not say.")
    @property
    def total_size(self) -> int:
        self.milieu.organism.stress(1)
        return self._всего

    @typhon_visible("How many members the archive holds.")
    @property
    def member_count(self) -> int:
        self.milieu.organism.stress(1)
        return self._членов


# ═════════════════════════ общее тело читателей ═════════════════════════

class _Читатель:
    """Открытый архив. Общее у ZipFile, TarFile, RarFile и SevenZipFile.

    ⚠ Члены перечисляются ОДИН раз и запоминаются: `infolist()` в цикле по членам — обычная
    форма, и повторный проход по solid-архиву обошёлся бы заново в полную распаковку.
    """

    def _усыновить(self, готовый):
        """Объект, собранный кодом модуля, — в этот: язык уже создал объект вызовом типа."""
        for к, з in готовый.__dict__.items():
            if к not in ("milieu", "_typhon_handle"):
                self.__dict__[к] = з

    def _начать(self, milieu, архив, байт, пароль, откуда=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._а = архив
        self._пароль = пароль
        self._записи = None
        self._заряжено = 0
        # Откуда открыт (путь или байты с томами, или член внешнего архива) — чтобы открыть
        # заново с другим паролем: у библиотеки пароль задаётся при открытии, а у образцов
        # он приходит позже — setpassword(pwd) или read(name, pwd=...).
        self._откуда = откуда
        # rar с зашифрованными заголовками, открытый без пароля: как у rarfile, конструктор не
        # падает, падают namelist() и прочие, пока не задан setpassword(pwd).
        self._ждёт = архив is None and откуда is not None
        if байт:
            milieu.organism.charge(байт)
            self._заряжено = байт

    def _живой(self):
        if self._а is None:
            if self.__dict__.get("_ждёт"):
                _не_то("the archive's file list is encrypted, password required: call "
                       "setpassword(pwd) first")
            _не_то("Attempt to use ZIP archive that was already closed")
        return self._а

    def _переоткрыть(self, пароль):
        """Тот же архив с другим паролем: открыть заново из источника, старый закрыть.
        Пароль проверяется сразу, где его есть чем проверить (зашифрованные заголовки)."""
        откуда = self.__dict__.get("_откуда")
        if откуда is None:
            _не_то("the password is given when opening this archive")
        if откуда[0] == "член":
            архив, _, _, _ = _открыть_вложенный(self.milieu, откуда[1], пароль)
        else:
            архив = _открыть(self.milieu, откуда[1], пароль, откуда[2])
        старый = self._а
        self._а = архив
        self._пароль = пароль
        self._записи = None
        self._ждёт = False
        self.__dict__.pop("_каталоги", None)
        if старый is not None:
            _закрыть_архив(self.milieu, старый)
        return self

    def _задать_пароль(self, pwd):
        """setpassword(pwd): действует на всё, что читается после."""
        пароль = _пароль(pwd)
        if пароль == self._пароль and not self.__dict__.get("_ждёт"):
            return None
        self._переоткрыть(пароль)
        return None

    def _члены(self):
        if self._записи is None:
            а = self._живой()
            with _у_библиотеки(self.milieu):
                записи = list(а.iter_entries())
            self.milieu.organism.stress_magnitude(len(записи), БИТ_ЧЛЕНОВ)
            self.milieu.organism.stress(len(записи))
            self._записи = записи
        return self._записи

    def _член(self, имя):
        имя = _строка(имя, "name")
        self.milieu.organism.stress_magnitude(len(имя), БИТ_ИМЕНИ)
        self.milieu.organism.stress(len(имя))
        for з in self._члены():
            if з.name == имя or (з.is_dir and _со_слэшем(з) == имя):
                return з
        return None

    def _имя_члена(self, член):
        if isinstance(член, (ZipInfo, TarInfo)):
            return член._запись.name if член._запись is not None else член._своё["name"]
        return _строка(член, "member")

    def _прочитать(self, имя, пароль=None):
        а = self._живой()
        # Каталог читается как пустые байты — так делают zipfile и rarfile.
        каталоги = self.__dict__.get("_каталоги")
        if каталоги is None:
            члены = self._члены()
            self.milieu.organism.stress(len(члены))
            каталоги = {(з.name or "").rstrip("/") for з in члены if з.is_dir}
            self.__dict__["_каталоги"] = каталоги
        if имя.rstrip("/") in каталоги:
            return b""
        if пароль is not None and _пароль(пароль) != self._пароль:
            # Пароль на один вызов: у библиотеки он задаётся при открытии, поэтому архив
            # открывается заново с этим паролем. Редкий путь — `read(name, pwd=...)`.
            а = self._с_паролем(_пароль(пароль))._живой()
        with _у_библиотеки(self.milieu, имя):
            return bytes(а.read(имя))

    def _с_паролем(self, пароль):
        """Пароль одного вызова (read/open/extract/extractall с pwd=), отличный от заданного:
        архив открывается заново с ним и дальше читается с ним."""
        return self._переоткрыть(пароль)

    def _поток(self, имя):
        а = self._живой()
        with _у_библиотеки(self.milieu, имя):
            return ExtFile(self.milieu, а.open_member(имя), а, имя)

    def _распаковать(self, path, members, filter):
        куда = "." if path is None else _строка(path, "path")
        self.milieu.organism.stress_magnitude(len(куда), БИТ_ИМЕНИ)
        self.milieu.organism.stress(len(куда))
        политика = _политика(_фильтр(filter))
        а = self._живой()
        self._создать_папку(куда)
        if members is None:
            with _у_библиотеки(self.milieu, куда):
                return ExtractResult(self.milieu, а.extractall(куда, policy=политика))
        if not isinstance(members, (list, tuple)):
            _не_тот_тип("members must be a list of names or members")
        self.milieu.organism.stress(len(members))
        итог = archivelib.ExtractReport()
        for м in members:
            имя = self._имя_члена(м)
            self.milieu.organism.stress_magnitude(len(имя), БИТ_ИМЕНИ)
            self.milieu.organism.stress(len(имя))
            # Член за членом: опасный и битый отмечаются в отчёте, а не роняют весь
            # список — так же, как у extractall библиотеки.
            метка = _СРЕДА.set(self.milieu)
            try:
                а.extract(имя, куда, policy=политика)
                итог.note_extracted(имя)
            except (archivelib.UnsafeMember, archivelib.SafetyViolation) as e:
                итог.note_unsafe(имя, str(e))
            except archivelib.CorruptArchive:
                итог.note_broken(имя)
            except archivelib.MemberNotFound:
                _не_то("There is no item named %r in the archive" % имя)
            finally:
                _СРЕДА.reset(метка)
        return ExtractResult(self.milieu, итог)

    def _извлечь_один(self, member, path, filter):
        имя = self._имя_члена(member)
        self.milieu.organism.stress_magnitude(len(имя), БИТ_ИМЕНИ)
        self.milieu.organism.stress(len(имя))
        куда = "." if path is None or path == "" else _строка(path, "path")
        политика = _политика(_фильтр(filter))
        self._создать_папку(куда)
        метка = _СРЕДА.set(self.milieu)
        try:
            путь = self._живой().extract(имя, куда, policy=политика)
        except (archivelib.UnsafeMember, archivelib.SafetyViolation):
            _не_то("refusing to extract %r: it would land outside %r or is not a plain "
                   "file; check() says why" % (имя, куда))
        finally:
            _СРЕДА.reset(метка)
        return путь if isinstance(путь, str) else posixpath.join(куда, имя)

    def _создать_папку(self, куда):
        """Папка назначения создаётся, как у `extractall` в Python: модель её не готовит."""
        with _у_библиотеки(self.milieu, куда):
            self.milieu.sfs.makedirs(куда, exist_ok=True)

    def _проверка(self):
        записи = self._члены()
        политика = _политика("data")
        опасные = []
        безопасные = []
        всего = 0
        for з in записи:
            имя = з.name or ""
            self.milieu.organism.stress_magnitude(len(имя), БИТ_ИМЕНИ)
            self.milieu.organism.stress(len(имя))
            всего += int(з.size_hint or 0)
            причина = self._опасна(з, имя, политика)
            if причина:
                опасные.append((имя, причина))
            else:
                безопасные.append(имя)
        # Коллизии считает библиотека: свой перебор разошёлся бы с тем, что она делает при
        # извлечении.
        пары = archivelib.find_collisions(безопасные) or []
        self.milieu.organism.stress(len(пары))
        столкновения = []
        for группа in пары:
            for и in (группа if isinstance(группа, (list, tuple)) else (группа,)):
                if isinstance(и, str):
                    столкновения.append(и)
        return SafetyReport(self.milieu, опасные, столкновения, всего, len(записи))

    def _опасна(self, запись, имя, политика):
        """Чем опасен член. Проверяет БИБЛИОТЕКА (`scan_name`), фасад только называет причину
        словами `tarfile`: у модели в памяти они."""
        try:
            archivelib.scan_name(имя, политика)
        except archivelib.ArchiveError as e:
            текст = str(e).lower()
            if "absolute" in текст or "drive" in текст or "unc" in текст:
                return "absolute path"
            if "travers" in текст or "outside" in текст or ".." in текст:
                return "outside destination"
            return "unsafe name"
        if запись.kind in ("fifo", "socket", "device"):
            return "special file"
        if запись.link_suspicious:
            return "suspicious link"
        return None

    def _проверить_все(self):
        """Первый член с битыми данными, или None — как `ZipFile.testzip()`."""
        а = self._живой()
        for з in self._члены():
            if з.is_dir or з.kind != "file":
                continue
            self.milieu.organism.stress(1)
            метка = _СРЕДА.set(self.milieu)
            try:
                поток = а.open_member(з.name)
                try:
                    for _ in поток.chunks(1 << 20):
                        self.milieu.organism.stress(1)
                finally:
                    поток.close()
            except archivelib.CorruptArchive:
                return з.name
            except (archivelib.PasswordRequired, archivelib.BadPassword):
                _не_то("File %r is encrypted, password required for extraction" % з.name)
            finally:
                _СРЕДА.reset(метка)
        return None

    def _закрыть(self):
        self.milieu.organism.stress(1)
        а = self._а
        self._а = None
        self._записи = None
        self._ждёт = False
        if а is not None:
            _закрыть_архив(self.milieu, а)
        if self._заряжено:
            self.milieu.organism.release(self._заряжено)
            self._заряжено = 0


def _открыть_читателя(milieu, file, pwd, тома=None, отложить=False):
    """→ (архив, байт, пароль, откуда). отложить=True (rarfile): архив с зашифрованными
    заголовками без пароля не роняет конструктор — архив None, ждёт setpassword."""
    if isinstance(file, ExtFile):
        return _открыть_вложенный(milieu, file, pwd, отложить)
    источник = _источник(milieu, file, "the archive")
    пароль = _пароль(pwd)
    байт = len(источник) if isinstance(источник, bytes) else 0
    откуда = ("источник", источник, тома)
    if отложить and пароль is None:
        архив = _открыть_или_ждать(milieu, lambda мост: archivelib.open(
            источник, password=None, volumes=тома, creature=мост), _имя_пути(источник))
        return архив, байт, пароль, откуда
    архив = _открыть(milieu, источник, пароль, тома)
    return архив, байт, пароль, откуда


def _открыть_или_ждать(milieu, открыть, что):
    """Открыть без пароля; заголовки зашифрованы (PasswordRequired) — None: ждём пароля."""
    мост = _организм(milieu)
    try:
        with _у_библиотеки(milieu, что):
            try:
                архив = открыть(мост)
            except archivelib.PasswordRequired:
                архив = None
    except BaseException:
        мост.отпустить_всё()
        raise
    if архив is None:
        мост.отпустить_всё()
        return None
    _МОСТЫ[id(архив)] = мост
    return архив


def _открыть_вложенный(milieu, член, pwd, отложить=False):
    """Член архива, открытый как архив: `zipfile.ZipFile(z.open("inner.zip"))`.

    ⚠ Через `archivelib.open_nested`, а не через байты члена: вложенный архив разбирается
    под организмом ВНЕШНЕГО, и каждый уровень дороже предыдущего. Через `read()` и новый
    `open()` матрёшка начинала бы с нуля на каждом уровне — ровно то, на что она и
    рассчитана.
    """
    milieu.organism.stress(1)
    if член._родитель is None or член._поток is None:
        _не_то("I/O operation on closed file.")
    пароль = _пароль(pwd)
    откуда = ("член", член, None)
    if отложить and пароль is None:
        архив = _открыть_или_ждать(milieu, lambda мост: archivelib.open_nested(
            член._родитель, член._имя, password=None), член._имя)
        return архив, 0, пароль, откуда
    with _у_библиотеки(milieu, член._имя):
        архив = archivelib.open_nested(член._родитель, член._имя, password=пароль)
    return архив, 0, пароль, откуда


# ═════════════════════════ zipfile ═════════════════════════

_ФОРМАТЫ_СНИМКОВ = {
    "zip": ("application/zip", "zip"),
    "tar": ("application/x-tar", "tar"),
    "tar.gz": ("application/gzip", "tgz"),
    "tar.bz2": ("application/x-bzip2", "tbz2"),
    "tar.xz": ("application/x-xz", "txz"),
}


def _предел_снимка():
    try:
        import provider_settings
    except ImportError:
        return 64 << 20
    return provider_settings.get("archives").get("create", {}).get("max_snapshot_bytes", 64 << 20)


def _снимок_архива(архив, serotonin):
    serotonin.stress(1)
    if архив._готово is not None:
        данные = архив._готово
    elif архив._w is None:
        _не_то("a snapshot needs an archive opened for writing in memory, not a reader or closed file")
    elif архив._куда is not None:
        _не_то("finish writing the file first, then use publish_result(file=path) with read access")
    else:
        предел = _предел_снимка()
        if предел == 0:
            _не_то("live snapshots are disabled. Once all members are added, call getvalue() first")
        try:
            данные = архив._w.snapshot(предел)
        except archivelib.SnapshotUnavailable as e:
            _не_то(str(e))
    return (данные, *_ФОРМАТЫ_СНИМКОВ[архив._формат_записи])


@typhon_type
class ZipFile(_Читатель):
    """Как `zipfile.ZipFile`: чтение любого архива и запись zip."""

    TYPHON_QUALNAME = "zipfile.ZipFile"
    TYPHON_DESCRIPTION = (
        ("An open zip: zipfile.ZipFile(file, mode='r', compression=ZIP_STORED, "
        "compresslevel=None). file is a file name, a file opened with 'rb', the "
        "archive's bytes, or a member opened with open() — an archive inside an archive. "
        "Encrypted: z.setpassword(b'secret'), or read(name, pwd=b'secret') for one call "
        "(pwd= when opening works too). mode 'r' reads: infolist(), namelist(), "
        "getinfo(name), read(name), open(name), extract, extractall. 'w' writes a new zip "
        "(to a file name, or None to build it in memory and finish with getvalue()), 'x' "
        "the same but refuses an existing file, 'a' adds to an existing one: "
        "writestr(name, data), write(filename, arcname), mkdir(name). Close it — a with "
        "block does — since closing is what finishes a zip being written."
        ' For an in-memory ZIP writer, print(z) previews a snapshot locally and publish_result(z) sends'
        ' it without closing z. Above the live snapshot limit, finish with z.getvalue() first. For disk,'
        ' close the writer and use publish_result(file=path).'))
    TYPHON_RETURNABLE = staticmethod(_снимок_архива)

    def __init__(self, milieu, архив=None, байт=0, пароль=None, писатель=None, куда=None,
                 откуда=None):
        self._начать(milieu, архив, байт, пароль, откуда)
        self._формат_записи = "zip"
        self._w = писатель
        self._куда = куда
        self._готово = None
        self._заряжено_записью = 0

    @typhon_constructor
    def _создать(self, file: object, mode: str = "r", compression: int = 0,
                 allowZip64: bool = True, compresslevel: int = None,
                 pwd: object = None) -> None:
        self._усыновить(ZipfileModule(self.milieu)._ZipFile(
            file, mode, compression, allowZip64, compresslevel, pwd))

    # ── чтение ──

    def _читающий(self):
        if self._w is not None:
            _не_то("read() requires mode 'r'; this archive is open for writing")
        return self._живой()

    @typhon_visible(
        "Every member, as ZipInfo objects with filename and file_size — what is inside and "
        "how big, in one call.")
    def infolist(self) -> list:
        self.milieu.organism.stress(1)
        self._читающий()
        return [ZipInfo(self.milieu, з) for з in self._члены()]

    @typhon_visible("Just the names of the members, in archive order; directories end with '/'.")
    def namelist(self) -> list:
        self.milieu.organism.stress(1)
        self._читающий()
        return [_со_слэшем(з) for з in self._члены()]

    @typhon_visible("The ZipInfo of one member by name.")
    def getinfo(self, name: str) -> "ZipInfo":
        self.milieu.organism.stress(1)
        self._читающий()
        з = self._член(name)
        if з is None:
            _не_то("There is no item named %r in the archive" % name)
        return ZipInfo(self.milieu, з)

    @typhon_visible(
        ("The bytes of one member. name may also be a ZipInfo. pwd is the password (bytes "
        "or a string)."))
    def read(self, name: object, pwd: object = None) -> bytes:
        self.milieu.organism.stress(1)
        if pwd is not None and _пароль(pwd) != self._пароль and self.__dict__.get("_w") is None:
            # пароль вызова — до всего прочего: у rar с зашифрованным списком без него
            # не прочесть даже имена
            self._с_паролем(_пароль(pwd))
        self._читающий()
        имя = self._имя_члена(name)
        self.milieu.organism.stress_magnitude(len(имя), БИТ_ИМЕНИ)
        self.milieu.organism.stress(len(имя))
        return self._прочитать(имя, pwd)

    @typhon_visible(
        ("Open one member for reading: read() or read(n) on what comes back, then close(). "
        "Only mode 'r' here; to add a member use writestr."))
    def open(self, name: object, mode: str = "r", pwd: object = None) -> "ExtFile":
        self.milieu.organism.stress(1)
        if mode != "r":
            _не_то("open() takes mode 'r' only; add members with writestr(name, data)")
        self._читающий()
        имя = self._имя_члена(name)
        self.milieu.organism.stress_magnitude(len(имя), БИТ_ИМЕНИ)
        self.milieu.organism.stress(len(имя))
        if pwd is not None and _пароль(pwd) != self._пароль:
            self._с_паролем(_пароль(pwd))
        return self._поток(имя)

    @typhon_visible(
        ("Unpack one member into path (the current folder if left out); returns the path "
        "written. An unsafe name is refused."))
    def extract(self, member: object, path: str = None, pwd: object = None,
                filter: str = None) -> str:
        self.milieu.organism.stress(1)
        self._читающий()
        if pwd is not None and _пароль(pwd) != self._пароль:
            self._с_паролем(_пароль(pwd))
        return self._извлечь_один(member, path, filter)

    @typhon_visible(
        ("Unpack everything (or the listed members) into path. Safe by default: a member "
        "that would land outside path, an absolute path, a special file or a link pointing"
        " away is refused and listed in what comes back; filter='fully_trusted' turns the "
        "checks off — only for archives you made. Returns a report: extracted(), unsafe(),"
        " clean."))
    def extractall(self, path: str = None, members: list = None, pwd: object = None,
                   filter: str = None) -> "ExtractResult":
        self.milieu.organism.stress(1)
        self._читающий()
        if pwd is not None and _пароль(pwd) != self._пароль:
            self._с_паролем(_пароль(pwd))
        return self._распаковать(path, members, filter)

    @typhon_visible(
        ("Check every member's data and return the name of the first damaged one, or None "
        "when all is well."))
    def testzip(self) -> str | None:
        self.milieu.organism.stress(1)
        self._читающий()
        return self._проверить_все()

    @typhon_visible(
        ("Set the password for encrypted members (bytes or text), as zipfile's "
        "setpassword: z.setpassword(b'secret') before read(); read(name, pwd=...) gives one "
        "for a single call."))
    def setpassword(self, pwd: object) -> None:
        self.milieu.organism.stress(1)
        if self._w is not None:
            _не_то("setpassword() applies to reading; zip archives are written unencrypted "
                   "here")
        return self._задать_пароль(pwd)

    @typhon_visible(
        ("+::Work out what is dangerous WITHOUT unpacking: members that would escape the "
        "destination, absolute paths, special files, links pointing away, colliding names,"
        " and the claimed total size. Look at this before extractall on an archive you did"
        " not make."))
    def check(self) -> "SafetyReport":
        self.milieu.organism.stress(1)
        self._читающий()
        return self._проверка()

    # ── запись ──

    def _пишущий(self):
        if self._w is None:
            if self._а is None and self._готово is None:
                _не_то("Attempt to write to ZIP archive that was already closed")
            _не_то("write() requires mode 'w', 'x', or 'a'")
        return self._w

    @typhon_visible(
        ("Add a member from bytes or a string. compress_type overrides the archive's "
        "compression for this one member."))
    def writestr(self, zinfo_or_arcname: object, data: object,
                 compress_type: int = None, compresslevel: int = None) -> None:
        self.milieu.organism.stress(1)
        w = self._пишущий()
        имя = self._имя_члена(zinfo_or_arcname)
        self.milieu.organism.stress_magnitude(len(имя), БИТ_ИМЕНИ)
        self.milieu.organism.stress(len(имя))
        сырые = _байты_или_строка(data, "data")
        self.milieu.organism.stress_magnitude(len(сырые), БИТ_ЧЛЕНА)
        время = None
        if isinstance(zinfo_or_arcname, ZipInfo) and zinfo_or_arcname._запись is None:
            # своё описание: его время и метод, как у zipfile
            время = _секунды(zinfo_or_arcname._своё["date_time"])
            if compress_type is None:
                compress_type = zinfo_or_arcname._своё.get("compress_type")
        метод = None if compress_type is None else _метод_записи(compress_type)
        self.milieu.organism.charge(len(сырые))
        self._заряжено_записью += len(сырые)
        with _у_библиотеки(self.milieu, имя):
            w.add_file(имя, сырые, method=метод, mtime=время)
        return None

    @typhon_visible(
        ("Add a file from disk: arcname is the name inside the archive (the file's own path"
        " if left out). A folder is added as a directory entry, as in Python — its "
        "contents are not walked."))
    def write(self, filename: str, arcname: str = None, compress_type: int = None,
              compresslevel: int = None) -> None:
        self.milieu.organism.stress(1)
        w = self._пишущий()
        путь = _строка(filename, "filename")
        self.milieu.organism.stress_magnitude(len(путь), БИТ_ИМЕНИ)
        self.milieu.organism.stress(len(путь))
        имя = _имя_в_архиве(путь if arcname is None else _строка(arcname, "arcname"))
        метод = None if compress_type is None else _метод_записи(compress_type)
        with _у_библиотеки(self.milieu, путь):
            шлюз = self.milieu.sfs
            время = _время_файла(шлюз, путь)
            if шлюз.is_dir(путь):
                w.add_dir(имя, mtime=время)
                return None
            сырые = _прочитать_через_шлюз(self.milieu, путь)
        self.milieu.organism.stress_magnitude(len(сырые), БИТ_ЧЛЕНА)
        self.milieu.organism.charge(len(сырые))
        self._заряжено_записью += len(сырые)
        with _у_библиотеки(self.milieu, имя):
            w.add_file(имя, сырые, method=метод, mtime=время)
        return None

    def _дописать_член(self, имя, сырые, время):
        """Прежний член при режиме 'a' — со своим временем."""
        w = self._пишущий()
        self.milieu.organism.charge(len(сырые))
        self._заряжено_записью += len(сырые)
        with _у_библиотеки(self.milieu, имя):
            w.add_file(имя, сырые, mtime=время)

    @typhon_visible("Add an empty directory entry.")
    def mkdir(self, zinfo_or_directory_name: object, mode: int = 511) -> None:
        self.milieu.organism.stress(1)
        w = self._пишущий()
        имя = self._имя_члена(zinfo_or_directory_name)
        self.milieu.organism.stress_magnitude(len(имя), БИТ_ИМЕНИ)
        self.milieu.organism.stress(len(имя))
        with _у_библиотеки(self.milieu, имя):
            w.add_dir(имя)
        return None

    @typhon_visible(
        ("+::Finish an archive opened for writing without a file name and return its bytes "
        "— call this INSTEAD of close(): zipfile.ZipFile(None, 'w'), writestr(…), then "
        "getvalue()."))
    def getvalue(self) -> bytes:
        self.milieu.organism.stress(1)
        if self._w is None:
            if self._готово is not None:
                return self._готово
            _не_то("getvalue() is for an archive being written")
        if self._куда is not None:
            _не_то("this archive is written to %r; close() it, then read the file" % self._куда)
        self._дописать()
        return self._готово

    def _дописать(self):
        w = self._w
        self._w = None
        try:
            with _у_библиотеки(self.milieu, self._куда):
                w.close()
                if self._куда is None:
                    self._готово = bytes(w.getvalue())
        finally:
            мост = _МОСТЫ.pop(id(w), None)
            if мост is not None:
                мост.отпустить_всё()
            if self._заряжено_записью:
                self.milieu.organism.release(self._заряжено_записью)
                self._заряжено_записью = 0

    @typhon_visible(
        "Close the archive. For one being written this is what finishes it — a zip that "
        "is never closed is finished at the end of the run.")
    @typhon_release
    def close(self) -> None:
        if self._w is not None:
            self.milieu.organism.stress(1)
            self._дописать()
            return None
        if self._готово is not None:
            self.milieu.organism.stress(1)
            self._готово = None
            return None
        self._закрыть()
        return None


def _есть(milieu, путь):
    with _у_библиотеки(milieu, путь):
        return bool(milieu.sfs.exists(путь))


def _прочитать_всё(milieu, путь):
    """Все члены существующего архива — для режима 'a': либа не дописывает в готовый
    архив, поэтому он собирается заново, прежние члены первыми и со своим временем."""
    архив = _открыть(milieu, путь)
    try:
        with _у_библиотеки(milieu, путь):
            записи = list(архив.iter_entries())
        milieu.organism.stress_magnitude(len(записи), БИТ_ЧЛЕНОВ)
        milieu.organism.stress(len(записи))
        итог = []
        for з in записи:
            время = int(з.mtime) if з.mtime else None
            if з.is_dir:
                итог.append((з.name, b"", True, время))
                continue
            if з.kind != "file":
                continue
            with _у_библиотеки(milieu, з.name):
                итог.append((з.name, bytes(архив.read(з.name)), False, время))
        return итог
    finally:
        _закрыть_архив(milieu, архив)


def _время_файла(шлюз, путь):
    """Время изменения файла — от шлюза (как ZipFile.write и tarfile.add в Python берут его
    у файла). Нет сведения — None: либа пишет минимум формата."""
    try:
        время = шлюз.mtime(путь)
    except (OSError, AttributeError):
        return None
    return None if время is None else int(время)


def _имя_в_архиве(путь):
    """Как `zipfile`: без корня и без `./` в начале, разделитель — `/`."""
    имя = путь.replace("\\", "/")
    while имя.startswith("./"):
        имя = имя[2:]
    имя = имя.lstrip("/")
    if not имя:
        _не_то("the name inside the archive is empty")
    return имя


def _метод_записи(compression):
    код = _целое(compression, "compression")
    if код in МЕТОД_ЗАПИСИ:
        return МЕТОД_ЗАПИСИ[код]
    if код in (ZIP_BZIP2, ZIP_LZMA):
        _не_то("writing ZIP_BZIP2 and ZIP_LZMA is restricted here; use ZIP_DEFLATED or "
               "ZIP_STORED (both read fine)")
    _не_то("That compression method is not supported")


@typhon_type
class ZipfileModule:
    """Точка входа `zipfile`."""
    TYPHON_MODULE = "zipfile"

    TYPHON_DESCRIPTION = (
        ("Zip archives: zipfile.ZipFile('a.zip') reads one — by file name, a file opened "
        "with 'rb', or its bytes; mode 'w' writes one. Open it in a with block — with "
        "zipfile.ZipFile('a.zip') as z: — or call close(). An error ends the run, so check"
        " first with is_zipfile(). More under 'members'."))

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    def _ZipFile(self, file: object, mode: str = "r", compression: int = ZIP_STORED,
                allowZip64: bool = True, compresslevel: int = None,
                pwd: object = None) -> "ZipFile":
        self.milieu.organism.stress(1)
        if mode not in ("r", "w", "x", "a"):
            _не_то("ZipFile requires mode 'r', 'w', 'x', or 'a'")
        if mode == "r":
            архив, байт, пароль, откуда = _открыть_читателя(self.milieu, file, pwd)
            if _вид(архив) != "zip":
                self.milieu.trace("opened as zip, but the bytes are another kind of archive",
                                  detail=_вид(архив))
            return ZipFile(self.milieu, архив, байт, пароль, откуда=откуда)
        return self._на_запись(file, mode, compression, compresslevel)

    def _на_запись(self, file, mode, compression, compresslevel):
        метод = _метод_записи(compression)
        уровень = 6 if compresslevel is None else _целое(compresslevel, "compresslevel")
        if уровень < 0 or уровень > 9:
            _не_то("compresslevel must be between 0 and 9")
        if is_script_file(file):
            _не_то("writing a zip into a file that is already open is restricted here: give "
                   "the file name — zipfile.ZipFile('out.zip', 'w') — or build it in memory "
                   "with zipfile.ZipFile(None, 'w') and write getvalue() into the file")
        if file is not None and not isinstance(file, str):
            _не_тот_тип("to write a zip give a file name, or None to build it in memory")
        куда = file
        старое = []
        if куда is not None:
            self.milieu.organism.stress_magnitude(len(куда), БИТ_ИМЕНИ)
            self.milieu.organism.stress(len(куда))
            есть = self._есть(куда)
            if mode == "x" and есть:
                _не_то("[Errno 17] File exists: %r" % куда)
            if mode == "a" and есть:
                старое = self._прочитать_всё(куда)
        мост = _организм(self.milieu)
        with _у_библиотеки(self.milieu, куда):
            писатель = archivelib.create(куда, format="zip", method=метод, level=уровень,
                                         creature=мост)
        _МОСТЫ[id(писатель)] = мост
        готовый = ZipFile(self.milieu, None, 0, None, писатель, куда)
        # 'a': библиотека не дописывает в готовый zip, поэтому он собирается заново —
        # прежние члены первыми, в прежнем порядке. Снаружи это то же, что дописать.
        for имя, данные, каталог, время in старое:
            if каталог:
                with _у_библиотеки(self.milieu, имя):
                    писатель.add_dir(имя, mtime=время)
            else:
                готовый._дописать_член(имя, данные, время)
        return готовый

    def _есть(self, путь):
        return _есть(self.milieu, путь)

    def _прочитать_всё(self, путь):
        return _прочитать_всё(self.milieu, путь)

    def _ZipInfo(self, filename: str = "NoName",
                date_time: tuple = (1980, 1, 1, 0, 0, 0)) -> "ZipInfo":
        self.milieu.organism.stress(1)
        имя = _строка(filename, "filename").replace("\\", "/")
        self.milieu.organism.stress_magnitude(len(имя), БИТ_ИМЕНИ)
        self.milieu.organism.stress(len(имя))
        _секунды(date_time)
        return ZipInfo(self.milieu, своё={"name": имя,
                                         "date_time": tuple(int(ч) for ч in date_time[:6])})

    @typhon_visible(
        ("Whether a file name, a file opened with 'rb' or bytes hold a zip. Never raises — "
        "use it before ZipFile, since an error ends the run."))
    def is_zipfile(self, filename: object) -> bool:
        return _опознать(self.milieu, filename, ("zip",))

    @typhon_visible("No compression.")
    @property
    def ZIP_STORED(self) -> int:
        self.milieu.organism.stress(1)
        return ZIP_STORED

    @typhon_visible("Deflate compression.")
    @property
    def ZIP_DEFLATED(self) -> int:
        self.milieu.organism.stress(1)
        return ZIP_DEFLATED

    @typhon_visible("members::bzip2 compression — read fine, writing it is restricted.")
    @property
    def ZIP_BZIP2(self) -> int:
        self.milieu.organism.stress(1)
        return ZIP_BZIP2

    @typhon_visible("members::LZMA compression — read fine, writing it is restricted.")
    @property
    def ZIP_LZMA(self) -> int:
        self.milieu.organism.stress(1)
        return ZIP_LZMA


# ═════════════════════════ tarfile ═════════════════════════

@typhon_type
class TarFile(_Читатель):
    """Как `tarfile.TarFile` на чтение."""

    TYPHON_QUALNAME = "tarfile.TarFile"
    TYPHON_DESCRIPTION = (
        ("An open tar (plain, .gz, .bz2 or .xz), from tarfile.open(). Reading: getnames(), "
        "getmembers(), getmember(name), extractfile(member), extractall(path); for member "
        "in tar walks the members. Writing (mode 'w', 'w:gz', 'w:bz2', 'w:xz', 'x…' or "
        "'a'): add(name, arcname), addfile(tarinfo, data). Close it — a with block does — "
        "since closing is what finishes a tar being written."
        ' For an in-memory TAR or gzip-compressed TAR writer, print(z) previews a snapshot locally and'
        ' publish_result(z) sends it without closing z. Above the live snapshot limit, finish with'
        ' z.getvalue() first. For TAR.BZ2 and TAR.XZ call getvalue() first. Compressed snapshots contain'
        ' a TAR archive. For disk, close the writer and use publish_result(file=path).'))
    TYPHON_RETURNABLE = staticmethod(_снимок_архива)

    def __init__(self, milieu, архив=None, байт=0, писатель=None, куда=None, формат="tar"):
        self._начать(milieu, архив, байт, None)
        self._формат_записи = формат
        self._w = писатель
        self._куда = куда
        self._готово = None
        self._заряжено_записью = 0

    def _живой(self):
        if self._w is not None:
            _не_то("this TarFile is open for writing; reading needs mode 'r'")
        if self._а is None:
            _не_то("TarFile is closed")
        return self._а

    # ── запись ──

    def _пишущий(self):
        if self._w is None:
            if self._а is None and self._готово is None:
                _не_то("TarFile is closed")
            _не_то("bad operation for mode 'r'")
        return self._w

    def _положить(self, имя, сырые, время, каталог=False):
        w = self._пишущий()
        if каталог:
            with _у_библиотеки(self.milieu, имя):
                w.add_dir(имя, mtime=время)
            return
        self.milieu.organism.stress_magnitude(len(сырые), БИТ_ЧЛЕНА)
        self.milieu.organism.charge(len(сырые))
        self._заряжено_записью += len(сырые)
        with _у_библиотеки(self.milieu, имя):
            w.add_file(имя, сырые, mtime=время)

    @typhon_visible(
        ("Add a file or a folder from disk: a folder is added with everything inside it, in"
        " sorted order; arcname is the name inside the archive. Times come from the files."))
    def add(self, name: str, arcname: str = None, recursive: bool = True,
            filter: object = None) -> None:
        self.milieu.organism.stress(1)
        self._пишущий()
        if filter is not None:
            _не_то("filter= is a function in tarfile, and functions cannot be passed here; "
                   "add the members you want one by one instead")
        путь = _строка(name, "name")
        self.milieu.organism.stress_magnitude(len(путь), БИТ_ИМЕНИ)
        self.milieu.organism.stress(len(путь))
        корень = _имя_в_архиве(путь if arcname is None else _строка(arcname, "arcname"))
        шлюз = self.milieu.sfs
        стопка = [(путь, корень)]
        while стопка:
            путь_, имя = стопка.pop()
            self.milieu.organism.stress(1)
            with _у_библиотеки(self.milieu, путь_):
                if not шлюз.exists(путь_):
                    raise FileNotFoundError(путь_)
                if шлюз.is_link(путь_):
                    # ссылок либа не пишет: ссылка пропускается, как недоступный файл
                    self.milieu.trace("a link is not added to the tar", detail=путь_)
                    continue
                время = _время_файла(шлюз, путь_)
                if шлюз.is_dir(путь_):
                    дети = sorted(_список_шлюза(self.milieu, путь_)) if recursive else []
                    сырые = None
                else:
                    сырые = _прочитать_через_шлюз(self.milieu, путь_)
            if сырые is None:
                self._положить(имя, b"", время, каталог=True)
                self.milieu.organism.stress_magnitude(len(дети), БИТ_ЧЛЕНОВ)
                self.milieu.organism.stress(len(дети))
                for ребёнок in reversed(дети):
                    стопка.append((posixpath.join(путь_, ребёнок),
                                   posixpath.join(имя, ребёнок)))
            else:
                self._положить(имя, сырые, время)
        return None

    @typhon_visible(
        ("Add a member from a TarInfo and its data: info = tarfile.TarInfo('a.txt'); "
        "info.size = len(data); tar.addfile(info, data). Exactly size bytes are taken."))
    def addfile(self, tarinfo: "TarInfo", fileobj: object = None) -> None:
        self.milieu.organism.stress(1)
        self._пишущий()
        if not isinstance(tarinfo, TarInfo):
            _не_тот_тип("addfile() takes a TarInfo: tarfile.TarInfo(name)")
        имя = _имя_в_архиве(tarinfo._имя())
        размер = tarinfo._размер()
        время = tarinfo.mtime
        if tarinfo._запись is not None and tarinfo._запись.is_dir or имя.endswith("/"):
            self._положить(имя.rstrip("/"), b"", время, каталог=True)
            return None
        if fileobj is None:
            if размер:
                _не_то("addfile() needs the data when size is not 0")
            сырые = b""
        elif isinstance(fileobj, ExtFile):
            сырые = fileobj.read(размер)
        elif is_script_file(fileobj):
            # tarfile читает из файла ровно size байт — так и здесь
            self.milieu.organism.stress_magnitude(размер, БИТ_АРХИВА)
            сырые = script_file_read(fileobj, размер)
            if isinstance(fileobj, ScriptFileToken):
                self.milieu.organism.release(len(сырые))
        else:
            сырые = _байты_или_строка(fileobj, "fileobj")
        if len(сырые) < размер:
            _не_то("unexpected end of data")
        self._положить(имя, сырые[:размер], время)
        return None

    @typhon_visible(
        ("+::Finish a tar opened for writing without a file name and return its bytes — "
        "call this INSTEAD of close(): tarfile.open(mode='w:gz'), add…, then getvalue()."))
    def getvalue(self) -> bytes:
        self.milieu.organism.stress(1)
        if self._w is None:
            if self._готово is not None:
                return self._готово
            _не_то("getvalue() is for a tar being written")
        if self._куда is not None:
            _не_то("this tar is written to %r; close() it, then read the file" % self._куда)
        self._дописать()
        return self._готово

    def _дописать(self):
        w = self._w
        self._w = None
        try:
            with _у_библиотеки(self.milieu, self._куда):
                w.close()
                if self._куда is None:
                    self._готово = bytes(w.getvalue())
        finally:
            мост = _МОСТЫ.pop(id(w), None)
            if мост is not None:
                мост.отпустить_всё()
            if self._заряжено_записью:
                self.milieu.organism.release(self._заряжено_записью)
                self._заряжено_записью = 0

    @typhon_visible("The names of the members, in archive order.")
    def getnames(self) -> list:
        self.milieu.organism.stress(1)
        self._живой()
        return [з.name for з in self._члены()]

    @typhon_visible("Every member as TarInfo objects.")
    def getmembers(self) -> list:
        self.milieu.organism.stress(1)
        self._живой()
        return [TarInfo(self.milieu, з) for з in self._члены()]

    @typhon_iter
    def _перебор(self):
        """`for member in tar` — TarInfo по порядку, как у tarfile."""
        self.milieu.organism.stress(1)
        return self.getmembers()

    @typhon_exclude
    def __iter__(self):
        return iter(self._перебор())

    @typhon_visible("The TarInfo of one member by name.")
    def getmember(self, name: str) -> "TarInfo":
        self.milieu.organism.stress(1)
        self._живой()
        з = self._член(name)
        if з is None:
            _не_то("filename %r not found" % name)
        return TarInfo(self.milieu, з)

    @typhon_visible(
        ("Open one member for reading: read() on what comes back, then close(). member is a"
        " name or a TarInfo. A directory gives None."))
    def extractfile(self, member: object) -> "ExtFile":
        self.milieu.organism.stress(1)
        self._живой()
        имя = self._имя_члена(member)
        з = self._член(имя)
        if з is None:
            _не_то("filename %r not found" % имя)
        if з.is_dir or з.kind not in ("file",):
            return None
        return self._поток(имя)

    @typhon_visible(
        ("Unpack everything (or the listed members) into path. filter= works as in Python "
        "3.12 and 'data' — the safe one — is the default: a member landing outside path, "
        "an absolute path, a special file or a link pointing away is refused and listed in"
        " what comes back. Returns a report: extracted(), unsafe(), clean."))
    def extractall(self, path: str = ".", members: list = None, filter: str = None) -> "ExtractResult":
        self.milieu.organism.stress(1)
        self._живой()
        return self._распаковать(path, members, filter)

    @typhon_visible(
        "Unpack one member into path. An unsafe member is refused.")
    def extract(self, member: object, path: str = "", filter: str = None) -> None:
        self.milieu.organism.stress(1)
        self._живой()
        self._извлечь_один(member, path, filter)
        return None

    @typhon_visible(
        ("+::Work out what is dangerous WITHOUT unpacking: members that would escape the "
        "destination, absolute paths, special files, links pointing away, colliding names."))
    def check(self) -> "SafetyReport":
        self.milieu.organism.stress(1)
        self._живой()
        return self._проверка()

    @typhon_visible(
        "Close the archive. For one being written this is what finishes it — a tar that is "
        "never closed is finished at the end of the run.")
    @typhon_release
    def close(self) -> None:
        if self._w is not None:
            self.milieu.organism.stress(1)
            self._дописать()
            return None
        if self._готово is not None:
            self.milieu.organism.stress(1)
            self._готово = None
            return None
        self._закрыть()
        return None


# Режим записи tarfile → формат писателя либы и уровень по умолчанию (как в Python:
# gzip и bzip2 — 9, xz — preset 6).
РЕЖИМЫ_ЗАПИСИ_TAR = {"": ("tar", None), "gz": ("tar.gz", 9), "bz2": ("tar.bz2", 9),
                     "xz": ("tar.xz", 6)}


@typhon_type
class TarfileModule:
    """Точка входа `tarfile`."""
    TYPHON_MODULE = "tarfile"

    TYPHON_DESCRIPTION = (
        ("Tar archives: tarfile.open('a.tar.gz') or tarfile.open(fileobj=f) with a file "
        "opened with 'rb' or the archive's bytes to read — compression is detected; "
        "tarfile.open('out.tar.gz', 'w:gz') to write, then add(). Open it in a with block "
        "or call close(). Check first with is_tarfile()."))

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    @typhon_visible(
        ("Open a tar: tarfile.open(name, mode, fileobj, compresslevel). Reading: name is a "
        "file name, or pass a file opened with 'rb' or the archive's bytes as fileobj (or "
        "as name); mode 'r', 'r:*', 'r:gz', 'r:bz2', 'r:xz' and the stream forms 'r|*'… — "
        "compression is detected. Writing: mode 'w' (no compression), 'w:gz', 'w:bz2', "
        "'w:xz', the same with 'x' to refuse an existing file, or 'a' to add to a plain "
        "tar. To build a tar in memory leave name out and finish with getvalue() instead "
        "of close()."))
    def open(self, name: object = None, mode: str = "r", fileobj: object = None,
             compresslevel: int = None) -> "TarFile":
        self.milieu.organism.stress(1)
        if not isinstance(mode, str):
            _не_тот_тип("mode must be a string")
        if mode[:1] in ("w", "a", "x"):
            return self._на_запись(name, mode, fileobj, compresslevel)
        if mode not in ("r", "r:*", "r:", "r:gz", "r:bz2", "r:xz", "r|*", "r|", "r|gz",
                        "r|bz2", "r|xz"):
            _не_то("mode must be 'r', 'r:*', 'r:gz', 'r:bz2' or 'r:xz'")
        источник = fileobj if fileobj is not None else name
        if источник is None:
            _не_то("nothing to open: give a file name or fileobj=")
        архив, байт, _, _ = _открыть_читателя(self.milieu, источник, None)
        if _вид(архив) not in ("tar", "cpio", "ar"):
            вид = _вид(архив)
            _закрыть_архив(self.milieu, архив)
            _не_то("file could not be opened successfully: it is a %s, not a tar" % вид)
        return TarFile(self.milieu, архив, байт)

    def _на_запись(self, name, mode, fileobj, compresslevel):
        действие, _, сжатие = mode.replace("|", ":").partition(":")
        if действие not in ("w", "x", "a") or сжатие not in РЕЖИМЫ_ЗАПИСИ_TAR or \
                (действие == "a" and сжатие):
            _не_то("mode must be 'w', 'w:gz', 'w:bz2', 'w:xz', the same with 'x', or 'a'")
        if fileobj is not None:
            _не_то("writing a tar into a file object is restricted here: give the file "
                   "name — tarfile.open('out.tar.gz', 'w:gz') — or leave name out, add the "
                   "members and write getvalue() into the file")
        формат, уровень = РЕЖИМЫ_ЗАПИСИ_TAR[сжатие]
        if compresslevel is not None:
            уровень = _целое(compresslevel, "compresslevel")
            if not 0 <= уровень <= 9 or (сжатие == "bz2" and уровень < 1):
                _не_то("compresslevel must be between %d and 9" % (1 if сжатие == "bz2" else 0))
        if name is not None and not isinstance(name, str):
            _не_тот_тип("to write a tar give a file name, or leave it out to build it in "
                        "memory")
        куда = name
        старое = []
        if куда is not None:
            self.milieu.organism.stress_magnitude(len(куда), БИТ_ИМЕНИ)
            self.milieu.organism.stress(len(куда))
            есть = _есть(self.milieu, куда)
            if действие == "x" and есть:
                _не_то("[Errno 17] File exists: %r" % куда)
            if действие == "a" and есть:
                архив = _открыть(self.milieu, куда)
                вид = getattr(архив, "format", None)
                _закрыть_архив(self.milieu, архив)
                if вид != "tar":
                    _не_то("file could not be opened successfully: mode 'a' adds only to an "
                           "uncompressed tar")
                старое = _прочитать_всё(self.milieu, куда)
        мост = _организм(self.milieu)
        with _у_библиотеки(self.milieu, куда):
            писатель = archivelib.create(куда, format=формат,
                                         level=6 if уровень is None else уровень,
                                         creature=мост)
        _МОСТЫ[id(писатель)] = мост
        готовый = TarFile(self.milieu, None, 0, писатель, куда, формат)
        for имя, данные, каталог, время in старое:
            готовый._положить(имя, данные, время, каталог=каталог)
        return готовый

    def _TarInfo(self, name: str = "") -> "TarInfo":
        self.milieu.organism.stress(1)
        имя = _строка(name, "name")
        self.milieu.organism.stress_magnitude(len(имя), БИТ_ИМЕНИ)
        self.milieu.organism.stress(len(имя))
        return TarInfo(self.milieu, своё={"name": имя, "size": 0, "mtime": 0})

    @typhon_visible(
        "Whether a file name or bytes hold a tar (compressed or not). Never raises.")
    def is_tarfile(self, name: object) -> bool:
        return _опознать(self.milieu, name, ("tar",))


# ═════════════════════════ rarfile ═════════════════════════

@typhon_type
class RarFile(_Читатель):
    """Как `rarfile.RarFile`: тот же интерфейс, что `ZipFile` на чтение."""

    TYPHON_QUALNAME = "rarfile.RarFile"
    TYPHON_DESCRIPTION = (
        ("An open rar: rarfile.RarFile(file). Encrypted: rf.setpassword('secret'), or "
        "read(name, pwd='secret') for one call (pwd= when opening works too). For a "
        "multi-part rar "
        "opened by name the other parts are found next to the first (name.part2.rar … or "
        "name.r00 …); with bytes, pass the other parts as volumes, in order. infolist(), "
        "namelist(), getinfo(name), read(name), open(name), extract, extractall, "
        "testrar(). Close it, or use a with block."))

    def __init__(self, milieu, архив=None, байт=0, пароль=None, откуда=None):
        self._начать(milieu, архив, байт, пароль, откуда)

    @typhon_constructor
    def _создать(self, file: object, mode: str = "r", pwd: object = None,
                 volumes: list = None) -> None:
        self._усыновить(RarfileModule(self.milieu)._RarFile(file, mode, pwd, volumes))

    @typhon_visible(
        ("Set the password (text or bytes), as rarfile's setpassword: "
        "rf = rarfile.RarFile('a.rar'); rf.setpassword('secret'); then namelist(), read(). "
        "A rar with an encrypted file list opens without it, but lists nothing until it is "
        "set."))
    def setpassword(self, pwd: object) -> None:
        self.milieu.organism.stress(1)
        return self._задать_пароль(pwd)

    @typhon_visible("Every member as ZipInfo-like objects: filename, file_size, date_time.")
    def infolist(self) -> list:
        self.milieu.organism.stress(1)
        self._живой()
        return [ZipInfo(self.milieu, з) for з in self._члены()]

    @typhon_visible("The names of the members; directories end with '/'.")
    def namelist(self) -> list:
        self.milieu.organism.stress(1)
        self._живой()
        return [_со_слэшем(з) for з in self._члены()]

    @typhon_visible("The info of one member by name.")
    def getinfo(self, name: str) -> "ZipInfo":
        self.milieu.organism.stress(1)
        self._живой()
        з = self._член(name)
        if з is None:
            _не_то("Unknown member: %r" % name)
        return ZipInfo(self.milieu, з)

    @typhon_visible("The bytes of one member.")
    def read(self, name: object, pwd: object = None) -> bytes:
        self.milieu.organism.stress(1)
        if pwd is not None and _пароль(pwd) != self._пароль and self.__dict__.get("_w") is None:
            # пароль вызова — до всего прочего: у rar с зашифрованным списком без него
            # не прочесть даже имена
            self._с_паролем(_пароль(pwd))
        self._живой()
        имя = self._имя_члена(name)
        self.milieu.organism.stress_magnitude(len(имя), БИТ_ИМЕНИ)
        self.milieu.organism.stress(len(имя))
        return self._прочитать(имя, pwd)

    @typhon_visible("Open one member for reading: read() or read(n), then close().")
    def open(self, name: object, mode: str = "r", pwd: object = None) -> "ExtFile":
        self.milieu.organism.stress(1)
        if mode != "r":
            _не_то("rar archives are read-only")
        if pwd is not None and _пароль(pwd) != self._пароль:
            self._с_паролем(_пароль(pwd))
        self._живой()
        имя = self._имя_члена(name)
        self.milieu.organism.stress_magnitude(len(имя), БИТ_ИМЕНИ)
        self.milieu.organism.stress(len(имя))
        return self._поток(имя)

    @typhon_visible("Unpack one member into path; returns the path written.")
    def extract(self, member: object, path: str = None, pwd: object = None,
                filter: str = None) -> str:
        self.milieu.organism.stress(1)
        if pwd is not None and _пароль(pwd) != self._пароль:
            self._с_паролем(_пароль(pwd))
        self._живой()
        return self._извлечь_один(member, path, filter)

    @typhon_visible(
        ("Unpack everything into path. Safe by default; returns a report: extracted(), "
        "unsafe(), clean."))
    def extractall(self, path: str = None, members: list = None, pwd: object = None,
                   filter: str = None) -> "ExtractResult":
        self.milieu.organism.stress(1)
        if pwd is not None and _пароль(pwd) != self._пароль:
            self._с_паролем(_пароль(pwd))
        self._живой()
        return self._распаковать(path, members, filter)

    @typhon_visible(
        ("Check every member's data; stops the run at the first damaged one. Returns None "
        "when all is well."))
    def testrar(self) -> None:
        self.milieu.organism.stress(1)
        self._живой()
        плохой = self._проверить_все()
        if плохой is not None:
            _не_то("Bad CRC in member %r" % плохой)
        return None

    @typhon_visible(
        ("Whether the archive is solid (members compressed as one stream — reading one "
        "means unpacking those before it)."))
    def is_solid(self) -> bool:
        self.milieu.organism.stress(1)
        return bool(getattr(self._живой(), "is_solid", False))

    @typhon_visible(
        "Whether anything here needs a password — the headers or any member's data.")
    def needs_password(self) -> bool:
        self.milieu.organism.stress(1)
        return _нужен_пароль(self)

    @typhon_visible(
        "+::Work out what is dangerous WITHOUT unpacking.")
    def check(self) -> "SafetyReport":
        self.milieu.organism.stress(1)
        self._живой()
        return self._проверка()

    @typhon_visible("Close the archive.")
    @typhon_release
    def close(self) -> None:
        self._закрыть()
        return None


@typhon_type
class RarfileModule:
    """Точка входа `rarfile`."""
    TYPHON_MODULE = "rarfile"

    TYPHON_DESCRIPTION = (
        ("RAR archives (RAR3 and RAR5, encrypted and multi-part), read-only: "
        "rarfile.RarFile('a.rar'), with a file opened with 'rb' or the bytes too. Check "
        "first with is_rarfile()."))

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    def _RarFile(self, file: object, mode: str = "r", pwd: object = None,
                volumes: list = None) -> "RarFile":
        self.milieu.organism.stress(1)
        if mode != "r":
            _не_то("rar archives are read-only")
        тома = self._тома(file, volumes)
        архив, байт, пароль, откуда = _открыть_читателя(self.milieu, file, pwd, тома,
                                                        отложить=True)
        return RarFile(self.milieu, архив, байт, пароль, откуда=откуда)

    def _тома(self, file, volumes):
        if volumes is not None:
            if not isinstance(volumes, (list, tuple)):
                _не_тот_тип("volumes must be a list of the other parts, in order")
            self.milieu.organism.stress_magnitude(len(volumes), БИТ_ТОМОВ)
            self.milieu.organism.stress(len(volumes))
            тома = []
            for т in volumes:
                if isinstance(т, str):
                    self.milieu.organism.stress(len(т))
                    тома.append(т)
                elif isinstance(т, (bytes, bytearray)):
                    self.milieu.organism.stress_magnitude(len(т), БИТ_АРХИВА)
                    тома.append(bytes(т))
                else:
                    _не_тот_тип("each volume is a file name or bytes")
            return тома or None
        if not isinstance(file, str):
            return None
        return self._найти_тома(file) or None

    def _найти_тома(self, путь):
        """Соседние части многотомного RAR, как их ищет rarfile: `.partN.rar` или `.rNN`."""
        import re
        шлюз = self.milieu.sfs
        м = re.match(r"^(.*\.part)(\d+)(\.rar)$", путь, re.IGNORECASE)
        кандидаты = []
        if м:
            ширина = len(м.group(2))
            начало = int(м.group(2))
            for н in range(начало + 1, начало + ПРЕДЕЛ_ТОМОВ):
                кандидаты.append("%s%0*d%s" % (м.group(1), ширина, н, м.group(3)))
        elif путь.lower().endswith(".rar"):
            основа = путь[:-4]
            for н in range(0, ПРЕДЕЛ_ТОМОВ):
                кандидаты.append("%s.r%02d" % (основа, н))
        тома = []
        for к in кандидаты:
            self.milieu.organism.stress(1)
            with _у_библиотеки(self.milieu, к):
                есть = шлюз.exists(к)
            if not есть:
                break
            тома.append(к)
        return тома

    @typhon_visible("Whether a file name or bytes hold a rar. Never raises.")
    def is_rarfile(self, xfile: object) -> bool:
        return _опознать(self.milieu, xfile, ("rar",))


# ═════════════════════════ py7zr ═════════════════════════

@typhon_type
class SevenZipFile(_Читатель):
    """Как `py7zr.SevenZipFile` на чтение."""

    TYPHON_QUALNAME = "py7zr.SevenZipFile"
    TYPHON_DESCRIPTION = (
        ("An open 7z: py7zr.SevenZipFile(file, mode='r', password=None). getnames(), "
        "list(), readall(), read(targets), extractall(path), extract(path, targets). A 7z "
        "made with encrypted headers hides even the list of files: without the password "
        "nothing inside can be seen. Close it, or use a with block."))

    def __init__(self, milieu, архив=None, байт=0, пароль=None, откуда=None):
        self._начать(milieu, архив, байт, пароль, откуда)

    @typhon_constructor
    def _создать(self, file: object, mode: str = "r", password: object = None) -> None:
        self._усыновить(Py7zrModule(self.milieu)._SevenZipFile(file, mode, password))

    @typhon_visible("The names of the members.")
    def getnames(self) -> list:
        self.milieu.organism.stress(1)
        self._живой()
        return [з.name for з in self._члены()]

    @typhon_visible(
        "Every member as info objects with filename, file_size, is_dir().")
    def list(self) -> list:
        self.milieu.organism.stress(1)
        self._живой()
        return [ZipInfo(self.milieu, з, слэш=False) for з in self._члены()]

    @typhon_visible(
        "Every file as a dict {name: bytes}.")
    def readall(self) -> dict:
        self.milieu.organism.stress(1)
        self._живой()
        return self._словарь(None)

    @typhon_visible(
        "The listed files as a dict {name: bytes}.")
    def read(self, targets: list = None) -> dict:
        self.milieu.organism.stress(1)
        self._живой()
        if targets is not None and not isinstance(targets, (list, tuple)):
            _не_тот_тип("targets must be a list of names")
        return self._словарь(targets)

    def _словарь(self, цели):
        нужные = None if цели is None else set(_строка(ц, "target") for ц in цели)
        итог = {}
        for з in self._члены():
            if з.is_dir or з.kind != "file":
                continue
            if нужные is not None and з.name not in нужные:
                continue
            итог[з.name] = self._прочитать(з.name)
        return итог

    @typhon_visible(
        ("Unpack everything into path. Safe by default; returns a report: extracted(), "
        "unsafe(), clean."))
    def extractall(self, path: str = None, filter: str = None) -> "ExtractResult":
        self.milieu.organism.stress(1)
        self._живой()
        return self._распаковать(path, None, filter)

    @typhon_visible(
        "Unpack the listed members into path.")
    def extract(self, path: str = None, targets: list = None,
                filter: str = None) -> "ExtractResult":
        self.milieu.organism.stress(1)
        self._живой()
        return self._распаковать(path, targets, filter)

    @typhon_visible(
        "Check every member's data: True when all is well.")
    def test(self) -> bool:
        self.milieu.organism.stress(1)
        self._живой()
        return self._проверить_все() is None

    @typhon_visible(
        "Whether anything here needs a password — the headers or any member's data.")
    def needs_password(self) -> bool:
        self.milieu.organism.stress(1)
        return _нужен_пароль(self)

    @typhon_visible(
        ("Facts about the archive: solid, method_names, uncompressed (total size once "
        "unpacked)."))
    def archiveinfo(self) -> "ArchiveInfo":
        self.milieu.organism.stress(1)
        а = self._живой()
        записи = self._члены()
        методы = []
        for з in записи:
            for м in (з.method or "").split("+"):
                if м and м not in методы:
                    методы.append(м)
        self.milieu.organism.stress(len(методы))
        return ArchiveInfo(self.milieu, bool(getattr(а, "is_solid", False)), методы,
                           sum(int(з.size_hint or 0) for з in записи),
                           bool(getattr(а, "headers_encrypted", False)))

    @typhon_visible("+::Work out what is dangerous WITHOUT unpacking.")
    def check(self) -> "SafetyReport":
        self.milieu.organism.stress(1)
        self._живой()
        return self._проверка()

    @typhon_visible("Close the archive.")
    @typhon_release
    def close(self) -> None:
        self._закрыть()
        return None


def _нужен_пароль(читатель):
    if читатель._а is None and читатель.__dict__.get("_ждёт"):
        return True
    а = читатель._живой()
    if getattr(а, "headers_encrypted", False):
        return True
    return any(з.encrypted for з in читатель._члены())


@typhon_type
class ArchiveInfo:
    """Сведения об архиве 7z — как `py7zr.ArchiveInfo`."""

    TYPHON_DESCRIPTION = (
        "Facts about a 7z: solid, method_names, uncompressed.")

    def __init__(self, milieu, сплошной=False, методы=None, всего=0, заголовки=False):
        self.milieu = milieu
        self._typhon_handle = None
        self._сплошной = сплошной
        self._методы = list(методы or [])
        self._всего = всего
        self._заголовки = заголовки

    @typhon_visible("Whether members are compressed together as one stream, as ArchiveInfo.solid.")
    @property
    def solid(self) -> bool:
        self.milieu.organism.stress(1)
        return self._сплошной

    @typhon_visible(
        "The compression methods used, such as ['lzma2'] or ['bcj', 'lzma2'], as "
        "ArchiveInfo.method_names.")
    @property
    def method_names(self) -> list:
        self.milieu.organism.stress(1)
        return list(self._методы)

    @typhon_visible("Total size of the members once unpacked, as ArchiveInfo.uncompressed.")
    @property
    def uncompressed(self) -> int:
        self.milieu.organism.stress(1)
        return self._всего

    @typhon_visible(
        "members,+::Whether even the list of files is encrypted (7z -mhe).")
    @property
    def headers_encrypted(self) -> bool:
        self.milieu.organism.stress(1)
        return self._заголовки


@typhon_type
class Py7zrModule:
    """Точка входа `py7zr`."""
    TYPHON_MODULE = "py7zr"

    TYPHON_DESCRIPTION = (
        ("7z archives, read-only: py7zr.SevenZipFile('a.7z'), with a file opened with 'rb' "
        "or the bytes too. Writing 7z is restricted — zipfile and tarfile write archives. "
        "Check first with is_7zfile()."))

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    def _SevenZipFile(self, file: object, mode: str = "r",
                     password: object = None) -> "SevenZipFile":
        self.milieu.organism.stress(1)
        if mode != "r":
            _не_то("writing 7z archives is restricted here; to pack files use zipfile "
                   "with mode 'w' or tarfile with mode 'w:xz'")
        архив, байт, пароль, откуда = _открыть_читателя(self.milieu, file, password)
        return SevenZipFile(self.milieu, архив, байт, пароль, откуда=откуда)

    @typhon_visible("Whether a file name or bytes hold a 7z. Never raises.")
    def is_7zfile(self, file: object) -> bool:
        return _опознать(self.milieu, file, ("7z",))


# ═════════════════════════ gzip, bz2, lzma ═════════════════════════

@typhon_type
class CompressedFile:
    """Файл, открытый `gzip.open` / `bz2.open` / `lzma.open`."""

    TYPHON_DESCRIPTION = (
        ("A compressed file opened with gzip.open, bz2.open or lzma.open: read() in mode "
        "'rb' or 'rt', write(data) in mode 'wb' or 'wt', for line in f. Close it — a with "
        "block does — since for writing that is what saves the file."))

    def __init__(self, milieu, вид="gzip", путь=None, режим="rb", данные=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._вид = вид
        self._путь = путь
        self._режим = режим
        self._данные = данные
        self._позиция = 0
        self._запись = [] if режим[0] in "wax" else None
        self._заряжено = 0
        self._закрыт = False
        if данные is not None:
            milieu.organism.charge(len(данные))
            self._заряжено = len(данные)

    def _живой(self):
        if self._закрыт:
            _не_то("I/O operation on closed file.")

    @typhon_visible(
        "Read the rest (or at most size bytes): bytes in 'rb', text in 'rt'.")
    def read(self, size: int = -1) -> bytes | str:
        self.milieu.organism.stress(1)
        self._живой()
        if self._запись is not None:
            _не_то("read() on a file opened for writing")
        сколько = _целое(size, "size")
        if сколько < 0:
            кусок = self._данные[self._позиция:]
        else:
            кусок = self._данные[self._позиция:self._позиция + сколько]
        self._позиция += len(кусок)
        if self._режим.endswith("t"):
            return кусок.decode("utf-8", "replace")
        return кусок

    @typhon_visible("The lines of a file opened in text mode 'rt', as a list of strings.")
    def readlines(self) -> list:
        self.milieu.organism.stress(1)
        текст = self.read()
        if isinstance(текст, bytes):
            текст = текст.decode("utf-8", "replace")
        строки = текст.splitlines(True)
        self.milieu.organism.stress(len(строки))
        return строки

    @typhon_iter
    def _перебор(self):
        """`for line in f` — строки, как у файла: str в 'rt', bytes в 'rb'."""
        self.milieu.organism.stress(1)
        if self._режим.endswith("t"):
            return self.readlines()
        данные = self.read()
        строки = данные.splitlines(True)
        self.milieu.organism.stress(len(строки))
        return строки

    @typhon_exclude
    def __iter__(self):
        return iter(self._перебор())

    @typhon_visible("Write bytes ('wb') or a string ('wt'). Returns how much was written.")
    def write(self, data: object) -> int:
        self.milieu.organism.stress(1)
        self._живой()
        if self._запись is None:
            _не_то("write() on a file opened for reading")
        if self._режим.endswith("t"):
            сырые = _строка(data, "data").encode("utf-8")
        else:
            сырые = _байты(data, "data")
        self.milieu.organism.stress_magnitude(len(сырые), БИТ_ЧЛЕНА)
        self.milieu.organism.charge(len(сырые))
        self._заряжено += len(сырые)
        self._запись.append(сырые)
        return len(data)

    @typhon_visible("Close the file; in a write mode this compresses and saves it.")
    @typhon_release
    def close(self) -> None:
        if self._закрыт:
            return None
        self.milieu.organism.stress(1)
        self._закрыт = True
        try:
            if self._запись is not None:
                # Как gzip.open у Python: в заголовке — имя файла без «.gz». Уровень по
                # умолчанию — как у Python: gzip и bz2 — 9, lzma — preset 6.
                имя = posixpath.basename(self._путь)
                for хвост in (".gz", ".bz2", ".xz", ".lzma"):
                    if имя.endswith(хвост) and len(имя) > len(хвост):
                        имя = имя[:-len(хвост)]
                        break
                _сжать(self.milieu, self._вид, b"".join(self._запись),
                       6 if self._вид == "lzma" else 9, куда=self._путь, имя=имя or "data")
        finally:
            self._данные = None
            self._запись = None
            if self._заряжено:
                self.milieu.organism.release(self._заряжено)
                self._заряжено = 0
        return None


ФОРМАТ_СЖАТИЯ = {"gzip": "gz", "bz2": "bz2", "lzma": "xz"}


def _без_имени_gzip(сырые):
    """Убрать имя из заголовка gzip (флаг FNAME): `gzip.compress` в Python имени не пишет,
    а писатель либы пишет всегда — у одиночного файла член обязан иметь имя."""
    if len(сырые) < 10 or not сырые[3] & 0x08 or сырые[3] & 0x04:
        return сырые
    конец = сырые.index(b"\x00", 10)
    return сырые[:3] + bytes([сырые[3] & ~0x08 & 0xff]) + сырые[4:10] + сырые[конец + 1:]


def _сжать(milieu, вид, сырые, уровень, куда=None, имя=None, время=0):
    """Сжатие одиночного потока — писателем либы (`archivelib.create`, формат gz/bz2/xz).

    В память (`куда` None) — для `compress()`; в файл — для `open(..., 'wb')`, тогда либа
    пишет через дверь прямо в шлюз. Работа и память — под организмом скрипта через мост.
    """
    milieu.organism.stress(1)
    milieu.organism.stress_magnitude(len(сырые), БИТ_ЧЛЕНА)
    milieu.organism.stress(len(сырые))
    мост = _организм(milieu)
    try:
        with _у_библиотеки(milieu, куда):
            w = archivelib.create(куда, format=ФОРМАТ_СЖАТИЯ[вид], level=уровень,
                                  creature=мост)
            w.add_file(имя or "data", сырые, mtime=время)
            w.close()
            выход = bytes(w.getvalue()) if куда is None else b""
    finally:
        мост.отпустить_всё()
    if вид == "gzip" and куда is None and имя is None:
        выход = _без_имени_gzip(выход)
    return выход


def _разжать(milieu, вид, сырые):
    """Разжатие — ЧЕРЕЗ библиотеку: у неё это под организмом, потоком с окном у курсора,
    бомба упрётся в потолок, а не съест память. Склеенные члены gzip читаются все, как в
    Python."""
    milieu.organism.stress(1)
    milieu.organism.stress_magnitude(len(сырые), БИТ_АРХИВА)
    архив = _открыть(milieu, сырые)
    try:
        if _вид(архив) != "compressed":
            _не_то({"gzip": "Not a gzipped file", "bz2": "Invalid data stream",
                    "lzma": "Input format not supported by decoder"}[вид])
        with _у_библиотеки(milieu):
            имена = архив.namelist()
            if not имена:
                return b""
            return bytes(архив.read(имена[0]))
    finally:
        _закрыть_архив(milieu, архив)


class _Сжатие:
    """Общее тело точек входа gzip, bz2 и lzma."""

    _ВИД = "gzip"

    def _init(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    def _decompress(self, data):
        return _разжать(self.milieu, self._ВИД, _байты(data, "data"))

    def _compress(self, data, уровень, время=0):
        у = _целое(уровень, "compresslevel")
        if у < 0 or у > 9 or (self._ВИД == "bz2" and у < 1):
            _не_то("compresslevel must be between %d and 9" % (1 if self._ВИД == "bz2" else 0))
        if время is None:
            время = 0
        return _сжать(self.milieu, self._ВИД, _байты(data, "data"), у,
                      время=_целое(время, "mtime"))

    def _open(self, filename, mode):
        self.milieu.organism.stress(1)
        if is_script_file(filename):
            if mode not in ("r", "rb", "rt"):
                _не_то("writing into a file that is already open is restricted here: write "
                       "%s.compress(data) into it — f.write(%s.compress(data)) — or give "
                       "%s.open() a file name" % ((self._ВИД,) * 3))
            сырые = _прочитать_открытый(self.milieu, filename)
            return CompressedFile(self.milieu, self._ВИД, "", "rt" if mode == "rt" else "rb",
                                  _разжать(self.milieu, self._ВИД, сырые))
        путь = _строка(filename, "filename")
        self.milieu.organism.stress_magnitude(len(путь), БИТ_ИМЕНИ)
        self.milieu.organism.stress(len(путь))
        if mode in ("r", "rb", "rt"):
            режим = "rt" if mode == "rt" else "rb"
            with _у_библиотеки(self.milieu, путь):
                сырые = _прочитать_через_шлюз(self.milieu, путь)
            return CompressedFile(self.milieu, self._ВИД, путь, режим,
                                  _разжать(self.milieu, self._ВИД, сырые))
        if mode in ("w", "wb", "wt", "x", "xb", "xt"):
            if mode[0] == "x":
                with _у_библиотеки(self.milieu, путь):
                    if self.milieu.sfs.exists(путь):
                        _не_то("[Errno 17] File exists: %r" % путь)
            return CompressedFile(self.milieu, self._ВИД, путь,
                                  "wt" if mode.endswith("t") else "wb")
        _не_то("mode must be 'rb', 'rt', 'wb' or 'wt'")


@typhon_type
class GzipModule(_Сжатие):
    """Точка входа `gzip`."""
    TYPHON_MODULE = "gzip"

    _ВИД = "gzip"
    TYPHON_DESCRIPTION = (
        ("gzip: decompress(data), compress(data), open(filename, mode) — for line in f "
        "reads it line by line. For a .tar.gz use tarfile."))

    def __init__(self, milieu):
        self._init(milieu)

    @typhon_visible("Decompress gzip bytes. Several concatenated members are read whole.")
    def decompress(self, data: bytes) -> bytes:
        return self._decompress(data)

    @typhon_visible("Compress bytes with gzip; compresslevel 0-9.")
    def compress(self, data: bytes, compresslevel: int = 9, mtime: int = None) -> bytes:
        return self._compress(data, compresslevel, mtime)

    @typhon_visible(
        ("Open a .gz file: 'rb' or 'rt' to read, 'wb' or 'wt' to write. Then read() or "
        "write(), and close()."))
    def open(self, filename: str, mode: str = "rb") -> "CompressedFile":
        return self._open(filename, mode)

    @typhon_visible(
        "members,+::The file name stored in a gzip header, or '' when there is none.")
    def stored_name(self, data: bytes) -> str:
        self.milieu.organism.stress(1)
        сырые = _байты(data, "data")
        self.milieu.organism.stress_magnitude(len(сырые), БИТ_АРХИВА)
        return archivelib.gzip_stored_name(сырые[:65536]) or ""


@typhon_type
class Bz2Module(_Сжатие):
    """Точка входа `bz2`."""
    TYPHON_MODULE = "bz2"

    _ВИД = "bz2"
    TYPHON_DESCRIPTION = (
        "bz2: decompress(data), compress(data), open(filename, mode).")

    def __init__(self, milieu):
        self._init(milieu)

    @typhon_visible("Decompress bzip2 bytes.")
    def decompress(self, data: bytes) -> bytes:
        return self._decompress(data)

    @typhon_visible("Compress bytes with bzip2; compresslevel 1-9.")
    def compress(self, data: bytes, compresslevel: int = 9) -> bytes:
        return self._compress(data, compresslevel)

    @typhon_visible("Open a .bz2 file: 'rb', 'rt', 'wb' or 'wt'.")
    def open(self, filename: str, mode: str = "rb") -> "CompressedFile":
        return self._open(filename, mode)


@typhon_type
class LzmaModule(_Сжатие):
    """Точка входа `lzma`."""
    TYPHON_MODULE = "lzma"

    _ВИД = "lzma"
    TYPHON_DESCRIPTION = (
        "lzma (.xz): decompress(data), compress(data), open(filename, mode).")

    def __init__(self, milieu):
        self._init(milieu)

    @typhon_visible("Decompress .xz bytes.")
    def decompress(self, data: bytes) -> bytes:
        return self._decompress(data)

    @typhon_visible("Compress bytes into the .xz format.")
    def compress(self, data: bytes, preset: int = 6) -> bytes:
        return self._compress(data, preset)

    @typhon_visible("Open a .xz file: 'rb', 'rt', 'wb' or 'wt'.")
    def open(self, filename: str, mode: str = "rb") -> "CompressedFile":
        return self._open(filename, mode)


# ═════════════════════════ base64, binascii ═════════════════════════

def _вход_кодека(milieu, данные):
    """Вход кодека: байты или ASCII-строка, как принимает стандартная библиотека."""
    milieu.organism.stress(1)
    if isinstance(данные, str):
        try:
            данные = данные.encode("ascii")
        except UnicodeEncodeError:
            _не_то("string argument should contain only ASCII characters")
    if not isinstance(данные, (bytes, bytearray)):
        _не_тот_тип("a bytes-like object is required, not %r" % type(данные).__name__)
    данные = bytes(данные)
    milieu.organism.stress_magnitude(len(данные), БИТ_ЧЛЕНА)
    milieu.organism.stress(len(данные))
    return данные


def _ничто(значение):
    """None остаётся None, остальное — байты. Для необязательных байтовых параметров."""
    if значение is None:
        return None
    if isinstance(значение, str):
        return значение.encode("ascii", "ignore")
    if isinstance(значение, (bytes, bytearray)):
        return bytes(значение)
    _не_тот_тип("this parameter must be bytes or None")


def _кодек(milieu, функция, данные, **кв):
    """Общее тело всех кодировок: заряд по длине ВХОДА и до работы — декодирование
    расширяет данные, платить после значит дать блобу развернуться."""
    вход = _вход_кодека(milieu, данные)
    мост = _организм(milieu)
    try:
        with _у_библиотеки(milieu):
            return функция(вход, creature=мост, **кв)
    finally:
        мост.отпустить_всё()


@typhon_type
class Base64Module:
    """Точка входа `base64`: имена и параметры — как у стандартной библиотеки."""
    TYPHON_MODULE = "base64"

    TYPHON_DESCRIPTION = (
        "base64: b64, urlsafe b64, b32, b32hex, b16, b85 and Ascii85, both ways.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    @typhon_visible("Encode bytes; altchars replaces '+/', e.g. b'-_'.")
    def b64encode(self, s: object, altchars: object = None) -> bytes:
        return _кодек(self.milieu, archivelib.b64encode, s, altchars=_ничто(altchars))

    @typhon_visible(
        "Decode base64. As in Python, characters outside the alphabet are silently dropped "
        "unless validate=True.")
    def b64decode(self, s: object, altchars: object = None, validate: bool = False) -> bytes:
        return _кодек(self.milieu, archivelib.b64decode, s, altchars=_ничто(altchars),
                      validate=bool(validate))

    @typhon_visible("Encode with the URL-safe alphabet: - and _ instead of + and /.")
    def urlsafe_b64encode(self, s: object) -> bytes:
        return _кодек(self.milieu, archivelib.urlsafe_b64encode, s)

    @typhon_visible("Decode URL-safe base64.")
    def urlsafe_b64decode(self, s: object) -> bytes:
        return _кодек(self.milieu, archivelib.urlsafe_b64decode, s)

    @typhon_visible("Encode as base85 (RFC 1924) — not the same as Ascii85.")
    def b85encode(self, b: object, pad: bool = False) -> bytes:
        return _кодек(self.milieu, archivelib.b85encode, b, pad=bool(pad))

    @typhon_visible("Decode base85 (RFC 1924).")
    def b85decode(self, b: object) -> bytes:
        return _кодек(self.milieu, archivelib.b85decode, b)

    @typhon_visible("codecs::Encode, the same as b64encode.")
    def standard_b64encode(self, s: object) -> bytes:
        return _кодек(self.milieu, archivelib.standard_b64encode, s)

    @typhon_visible("codecs::Decode base64, the same as b64decode.")
    def standard_b64decode(self, s: object) -> bytes:
        return _кодек(self.milieu, archivelib.standard_b64decode, s)

    @typhon_visible("codecs::Encode as base64 with a newline every 76 characters (email form).")
    def encodebytes(self, s: object) -> bytes:
        return _кодек(self.milieu, archivelib.encodebytes, s)

    @typhon_visible("codecs::Decode base64 that has newlines in it.")
    def decodebytes(self, s: object) -> bytes:
        return _кодек(self.milieu, archivelib.decodebytes, s)

    @typhon_visible(
        "codecs::Encode as Ascii85 (Adobe): adobe wraps in <~ ~>, foldspaces writes four "
        "spaces as 'y', wrapcol breaks lines.")
    def a85encode(self, b: object, foldspaces: bool = False, wrapcol: int = 0,
                  pad: bool = False, adobe: bool = False) -> bytes:
        столбец = _целое(wrapcol, "wrapcol")
        if столбец < 0:
            _не_то("wrapcol must not be negative")
        # wrapcol=1 ставит перевод строки после каждого символа — выход удваивается сверх
        # обычного роста. Параметр под контролем скрипта, платим отдельно.
        self.milieu.organism.stress_magnitude(столбец, БИТ_ИМЕНИ)
        return _кодек(self.milieu, archivelib.a85encode, b, foldspaces=bool(foldspaces),
                      wrapcol=столбец, pad=bool(pad), adobe=bool(adobe))

    @typhon_visible("codecs::Decode Ascii85.")
    def a85decode(self, b: object, foldspaces: bool = False, adobe: bool = False) -> bytes:
        return _кодек(self.milieu, archivelib.a85decode, b, foldspaces=bool(foldspaces),
                      adobe=bool(adobe))

    @typhon_visible("codecs::Encode as base32.")
    def b32encode(self, s: object) -> bytes:
        return _кодек(self.milieu, archivelib.b32encode, s)

    @typhon_visible(
        "codecs::Decode base32; casefold accepts lowercase, map01 says how to read 0 and 1.")
    def b32decode(self, s: object, casefold: bool = False, map01: object = None) -> bytes:
        return _кодек(self.milieu, archivelib.b32decode, s, casefold=bool(casefold),
                      map01=_ничто(map01))

    @typhon_visible("codecs::Encode as base32hex — a different alphabet from b32encode.")
    def b32hexencode(self, s: object) -> bytes:
        return _кодек(self.milieu, archivelib.b32hexencode, s)

    @typhon_visible("codecs::Decode base32hex.")
    def b32hexdecode(self, s: object, casefold: bool = False) -> bytes:
        return _кодек(self.milieu, archivelib.b32hexdecode, s, casefold=bool(casefold))

    @typhon_visible("codecs::Encode as base16 (uppercase hex).")
    def b16encode(self, s: object) -> bytes:
        return _кодек(self.milieu, archivelib.b16encode, s)

    @typhon_visible("codecs::Decode base16; casefold accepts lowercase.")
    def b16decode(self, s: object, casefold: bool = False) -> bytes:
        return _кодек(self.milieu, archivelib.b16decode, s, casefold=bool(casefold))


@typhon_type
class BinasciiModule:
    """Точка входа `binascii`."""
    TYPHON_MODULE = "binascii"

    TYPHON_DESCRIPTION = (
        "binascii: hexlify, unhexlify, b2a_base64, a2b_base64.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    @typhon_visible(
        "Bytes to hex; sep puts a separator between bytes: hexlify(data, b':').")
    def hexlify(self, data: object, sep: object = None, bytes_per_sep: int = 1) -> bytes:
        return _кодек(self.milieu, archivelib.hexlify, data, sep=_ничто(sep),
                      bytes_per_sep=_целое(bytes_per_sep, "bytes_per_sep"))

    @typhon_visible("Hex back to bytes.")
    def unhexlify(self, hexstr: object) -> bytes:
        return _кодек(self.milieu, archivelib.unhexlify, hexstr)

    @typhon_visible("The same as hexlify, under its other name b2a_hex.")
    def b2a_hex(self, data: object) -> bytes:
        return _кодек(self.milieu, archivelib.hexlify, data)

    @typhon_visible("The same as unhexlify, under its other name a2b_hex.")
    def a2b_hex(self, hexstr: object) -> bytes:
        return _кодек(self.milieu, archivelib.unhexlify, hexstr)

    @typhon_visible("Bytes to one line of base64 with a newline.")
    def b2a_base64(self, data: object, newline: bool = True) -> bytes:
        return _кодек(self.milieu, archivelib.b2a_base64, data, newline=bool(newline))

    @typhon_visible("One line of base64 back to bytes.")
    def a2b_base64(self, string: object) -> bytes:
        return _кодек(self.milieu, archivelib.a2b_base64, string)


# ═════════════════════════ объявление ═════════════════════════
#
# ⚠ ФАСАД — ОБЪЕКТ, а не набор аргументов вызова: проверки проходят в конструкторе, то есть
# ДО регистрации.

# Типы, которые модули отдают как в Python: zipfile.ZipFile, tarfile.TarInfo…
ZipfileModule.TYPHON_EXPORTS = {"ZipFile": ZipFile, "ZipInfo": ZipInfo}
TarfileModule.TYPHON_EXPORTS = {"TarFile": TarFile, "TarInfo": TarInfo}
RarfileModule.TYPHON_EXPORTS = {"RarFile": RarFile}
Py7zrModule.TYPHON_EXPORTS = {"SevenZipFile": SevenZipFile}

ФАСАД = Facade(
    name="Archives",
    description=(
        "Archives and encodings: zipfile, tarfile, rarfile, py7zr, gzip, bz2, lzma, base64, "
        "binascii — archives by file name, as a file opened with 'rb', or as bytes. Reads zip, tar "
        "(.gz/.bz2/.xz), rar, 7z, cpio and ar; writes zip, tar (.gz/.bz2/.xz) and "
        "gz/bz2/xz. Unpacking is safe by default. "
        "Open archives in a with block, or call close(); an error ends the run, so check "
        "with is_zipfile() and friends first."
        ' Use print(z) to preview or publish_result(z) to send an in-memory archive. Finish BZ2 and XZ with getvalue() first.'),
    python_modules={м: м for м in ("zipfile", "tarfile", "rarfile", "py7zr", "gzip", "bz2",
                                     "lzma", "base64", "binascii")},
    objects=[ZipfileModule, TarfileModule, RarfileModule,
             Py7zrModule, GzipModule, Bz2Module, LzmaModule,
             Base64Module, BinasciiModule,
             ZipFile, TarFile, RarFile, SevenZipFile, ZipInfo, TarInfo, ExtFile,
             CompressedFile, ExtractResult, SafetyReport, ArchiveInfo],
    entries={
        "zipfile": ZipfileModule,
        "tarfile": TarfileModule,
        "rarfile": RarfileModule,
        "py7zr": Py7zrModule,
        "gzip": GzipModule,
        "bz2": Bz2Module,
        "lzma": LzmaModule,
        "base64": Base64Module,
        "binascii": BinasciiModule,
    },
    groups=[
        Group("codecs", "Less common encodings: base32, base32hex, base16, Ascii85, "
                        "standard_ and email forms"),
        Group("members", "More about members and results: kind, links, damaged and skipped "
                         "members, gzip header name, bzip2/LZMA constants"
                         ' Between entries, publish_result(z) snapshots a ZIP, TAR or TAR.GZ writer in memory without closing it.'),
    ],
)
